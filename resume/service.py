"""Operations shared by the HTTP API and the command-line tools."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from ruamel.yaml.error import YAMLError

from core.i18n import system_locale, t
from core.store import YamlStore, fingerprint, merge_into, to_plain

from . import langs, model, skills, versions
from .render import all_templates, get_renderer
from .render.fonts import catalog as font_catalog
from .render.raster import rasterize
from core.atomic import replace as atomic_replace


class Conflict(Exception):
    def __init__(self, current: Any):
        super().__init__("changed elsewhere")
        self.current = current


class Gone(KeyError):
    """The item was deleted meanwhile."""
    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ""   # KeyError's own puts quotes around it


class Studio:
    def __init__(self, data_path: str | Path):
        self.store = YamlStore(data_path, upgrade=model.migrate)
        self.data_dir = self.store.path.parent
        self.build_root = self.store.cache_dir / "build"
        self.versions = versions.Versions(self.store.state_dir)
        self.extra_state = lambda: {}  # the UI layer adds runtime info (e.g. Claude availability)
        self.on_subset_renamed: list = []   # (old id, new id) -> None: records kept outside the file follow along

    # ---- setup ---------------------------------------------------------
    def ensure_file(self) -> bool:
        """Create a skeleton resume.yaml if missing. Returns True if created. An existing file in
        an older format is rewritten in the current one, so Claude reads the same keys as SKILL.md."""
        if self.store.exists():
            with self.store.lock:
                try:
                    doc = self.store._yaml.load(self.store.read_text())
                    model.check(doc)
                except (OSError, ValueError, YAMLError):
                    return False   # the window opens and says what is wrong with it (web/app.js cannotOpen)
                if model.migrate(doc):
                    self.store.save(doc)
            return False
        self.store.path.parent.mkdir(parents=True, exist_ok=True)
        self.store.write_text(self.store.dump(model.skeleton(langs.match(system_locale()))))
        return True

    # ---- reading -------------------------------------------------------
    def probe(self) -> dict:
        """The state of a file that is a resume; raises when it can't be shown as one."""
        try:
            doc = self.store.peek()
        except (AttributeError, KeyError, TypeError):   # parts of the wrong kind: as it is, so check() names them
            doc = self.store._yaml.load(self.store.read_text())
        model.check(doc)
        return self.state()

    def state(self) -> dict:
        doc, digest = self.store.load()
        plain = to_plain(doc)
        plain["subsets"] = model.with_all(plain.get("subsets") or [], model.first_lang(doc))
        return {
            "doc": plain,
            "digest": digest,
            "hashes": model.hashes(doc),
            "warnings": model.validate(doc),
            "templates": all_templates(),
            "fonts": font_catalog(),
            "resume_langs": langs.catalog(),
            "layout_defaults": model.DEFAULT_LAYOUT,
            "data_path": str(self.store.path),
            "subset_versions": {str(v.get("id")): self.versions.status(str(v.get("id")), versions.content(doc, v))
                                for v in doc.get("subsets") or [] if not model.is_all(v)},
            "skills": skills.catalog(doc),
            "skills_review": self.skills_review(doc),
            **self.extra_state(),
        }

    # ---- the skill catalog (resume/skills.py) -------------------------------
    def _review_path(self) -> Path:
        return self.store.state_dir / "skill-review.json"

    def _reviewed(self) -> dict:
        try:
            d = json.loads(self._review_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return d if isinstance(d, dict) else {}

    @staticmethod
    def _notes(doc: Any) -> dict[str, str]:
        """The fact layer the levels are read from: each entry's notes and the profile's, by id."""
        out = {"profile": str((doc.get("profile") or {}).get("notes") or "").strip()}
        for e in doc.get("entries") or []:
            out[str(e.get("id"))] = str(e.get("notes") or "").strip()
        return {k: v for k, v in out.items() if v}

    def skills_review(self, doc: Any = None) -> list[str]:
        """Ids ('profile' or an entry's) whose notes changed since the AI last read them for the skill levels."""
        if doc is None:
            doc, _ = self.store.load()
        seen = self._reviewed()
        return [k for k, v in self._notes(doc).items() if seen.get(k) != fingerprint(v)]

    def mark_skills_reviewed(self, ids: list[str], notes: dict[str, str]) -> None:
        """The AI read these notes (as they were when it was asked) for the skill levels."""
        seen = self._reviewed()
        for k in ids:
            if k in notes:
                seen[k] = fingerprint(notes[k])
        p = self._review_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(seen, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        atomic_replace(tmp, p)

    def set_skill_level(self, name: str, level: str, why: str | None = None) -> dict:
        with self.store.lock:
            doc, _ = self.store.load()
            skills.set_level(doc, name, level, by="user", why=why)
            self.store.save(doc)
        return self.state()

    def use_skill(self, name: str, entry_id: str, on: bool) -> dict:
        """Name a skill in an entry's tech / take it out (the skill panel's "Used in" list)."""
        with self.store.lock:
            doc, _ = self.store.load()
            e = model.get_item(doc, "entry", entry_id)
            if e is None:
                raise KeyError(t("Entry {id} doesn't exist", id=entry_id))
            if skills.set_use(doc, name, e, on):
                self.store.save(doc)
        return self.state()

    def show_skill(self, name: str, subset_id: str, on: bool) -> dict:
        """Show a skill on a subset's skills lines, or hide it there (the skill panel's resume list)."""
        with self.store.lock:
            doc, _ = self.store.load()
            v = model.get_item(doc, "subset", subset_id)
            if v is None or model.is_all(v):
                raise KeyError(t("Subset {id} doesn't exist", id=subset_id))
            if skills.set_shown(doc, v, name, on):
                self.store.save(doc)
        return self.state()

    def settle_skills(self, names: list[str], accept: bool) -> dict:
        """Accept or dismiss the AI's pending readings of these skills (every pending one when `names` is empty)."""
        with self.store.lock:
            doc, _ = self.store.load()
            if not names:
                names = [s["name"] for s in skills.catalog(doc) if s["suggest"]]
            for n in names:
                skills.settle(doc, n, accept)
            self.store.save(doc)
        return self.state()

    # ---- writing (per item, so concurrent edits elsewhere survive) -----
    def update_item(self, kind: str, item_id: str | None, data: Any, base: str | None, renames: dict | None = None) -> dict:
        """`renames`: section ids changed by hand ({old: new}); what refers to them follows."""
        with self.store.lock:
            doc, _ = self.store.load()
            current = model.get_item(doc, kind, item_id)
            if current is None and kind == "subset" and str(item_id) == model.ALL_ID:
                current = self._add_all_subset(doc)
            if current is None and kind in ("entry", "subset"):
                raise Gone(t("This entry no longer exists") if kind == "entry" else t("This subset no longer exists"))
            if base and current is not None and fingerprint(current) != base:
                raise Conflict(to_plain(current))
            if kind in ("entry", "subset"):
                data = dict(data)
                new_id = str(data.get("id") or "").strip() or str(item_id)
                if kind == "subset" and model.ALL_ID in (str(item_id), new_id) and new_id != str(item_id):
                    raise ValueError(t("ALL is reserved for the full set: it can't be renamed or used for a subset"))
                if new_id != str(item_id):
                    self._check_id(doc, kind, new_id, str(item_id))
                data["id"] = new_id
                merge_into(current, data)
                if kind == "entry" and new_id != str(item_id):  # keep subsets pointing at it
                    for v in doc.get("subsets") or []:
                        refs = v.get("entries") or []
                        for i, ref in enumerate(refs):
                            if str(ref) == str(item_id):
                                refs[i] = new_id
            elif current is None:
                doc[kind] = data
            else:
                if kind == "sections" and renames:
                    self._rename_sections(doc, renames, data)
                    current = doc["sections"]
                contacts = to_plain(current.get("contacts") or []) if kind == "profile" else []
                before = [str(x) for x in (current.get("languages") or [])] if kind == "settings" else []
                doc[kind] = merge_into(current, data)
                if kind == "settings":  # a new resume language: the default sections get their titles in it
                    for lang in data.get("languages") or []:
                        if str(lang) not in before:
                            model.add_language_titles(doc, str(lang))
                if kind == "profile":
                    model.keep_hidden(doc, contacts)
            self.store.save(doc)
            if kind == "sections" and renames:
                self.versions.rename_sections({str(a): str(b) for a, b in renames.items() if str(a) != str(b)})
            if kind == "subset" and str(data["id"]) != str(item_id):
                self._rename_builds(str(item_id), str(data["id"]))
                self.versions.rename(str(item_id), str(data["id"]))
                for fn in self.on_subset_renamed:
                    fn(str(item_id), str(data["id"]))
        return self.state()

    def _check_id(self, doc: Any, kind: str, new_id: str, old_id: str = "") -> None:
        """An id must not be another item's, nor (a subset's) one whose versions are kept: they would be mixed or lost.
        Letters that differ only in case count as the same: the two would be one file on Windows."""
        taken = {str(x.get("id")).casefold() for x in doc.get("entries" if kind == "entry" else "subsets") or []}
        if new_id.casefold() in taken - {old_id.casefold()}:
            raise ValueError(t("ID {id} already exists", id=new_id))
        if kind == "subset" and new_id.casefold() != old_id.casefold() and self.versions.has(new_id):
            raise ValueError(t("ID {id} belonged to a deleted subset whose versions are kept. Please choose another ID", id=new_id))

    @staticmethod
    def _rename_sections(doc: Any, renames: dict, data: list[dict]) -> None:
        ids = [str(s.get("id")) for s in doc.get("sections") or []]
        steps = [(str(a), str(b)) for a, b in renames.items() if str(a) in ids and str(a) != str(b)]
        kept = set(ids) - {old for old, _ in steps}
        for _, new in steps:
            if not new or new in kept:
                raise ValueError(t("ID {id} already exists", id=new))
            kept.add(new)
        for old, _ in steps:   # all at once: one section may take the id another just gave up
            model.rename_section(doc, old, "\0" + old)
        for old, new in steps:
            model.rename_section(doc, "\0" + old, new)
        fits = {str(s.get("id")): s["fit"] for s in doc["sections"] if "fit" in s}
        for s in data:   # `data` replaces the sections next: it says what the old id said about the length range
            if str(s.get("id")) in {new for _, new in steps} & set(fits):
                s.setdefault("fit", fits[str(s["id"])])

    def hide_contact(self, subset_id: str, index: int, label: str, hide: bool) -> dict:
        """Leave one of the profile's contacts off one subset's resume, or show it again (the ticks under Profile)."""
        with self.store.lock:
            doc, _ = self.store.load()
            v = model.get_item(doc, "subset", subset_id)
            contacts = (doc.get("profile") or {}).get("contacts") or []
            if v is None or model.is_all(v):
                raise KeyError(t("This subset no longer exists"))
            if not 0 <= index < len(contacts) or str(contacts[index].get("label") or "") != label:
                raise Conflict(to_plain(contacts))
            model.set_contact_hidden(doc, v, index, hide)
            self.store.save(doc)
        return self.state()

    def put_back(self, kind: str, data: dict, at: int, refs: dict[str, int] | None = None) -> dict:
        """A subset or an entry deleted a moment ago, as it was, at its old place; `refs`: the subsets an entry was in
        ({subset id: its place there})."""
        with self.store.lock:
            doc, _ = self.store.load()
            key = "entries" if kind == "entry" else "subsets"
            item_id = str(data.get("id") or "")
            if not item_id or item_id == model.ALL_ID or model.get_item(doc, kind, item_id) is not None:
                raise ValueError(t("ID {id} already exists", id=item_id))
            if doc.get(key) is None:
                doc[key] = []
            doc[key].insert(max(0, min(int(at), len(doc[key]))), data)
            for sid, i in (refs or {}).items():
                v = model.get_item(doc, "subset", sid)
                if v is not None and not model.is_all(v) and item_id not in [str(x) for x in v.get("entries") or []]:
                    v.setdefault("entries", []).insert(max(0, int(i)), item_id)
            self.store.save(doc)
        return self.state()

    def _rename_builds(self, old_id: str, new_id: str) -> None:
        """A renamed job keeps its preview builds (JOB-1, JOB-1@zh, ...) under the new ID."""
        old, new = self._safe(old_id), self._safe(new_id)
        if old == new or not self.build_root.is_dir():
            return
        for d in list(self.build_root.iterdir()):
            name, at, lang = d.name.partition("@")
            if d.is_dir() and name == old:
                target = self.build_root / (new + at + lang)
                shutil.rmtree(target, ignore_errors=True)  # a leftover of an older job with the new ID
                try:
                    d.rename(target)
                except OSError:
                    pass  # busy (a render is writing it): the next render rebuilds it, a later delete prunes it

    @staticmethod
    def _add_all_subset(doc: Any) -> Any:
        if doc.get("subsets") is None:
            doc["subsets"] = []
        doc["subsets"].insert(0, model.default_all_subset(model.first_lang(doc)))
        return doc["subsets"][0]

    def create_entry(self, section: str, after: str | None = None) -> tuple[str, dict]:
        with self.store.lock:
            doc, _ = self.store.load()
            new_id = model.next_entry_id(doc)
            entry = {"id": new_id, "section": section, "title": "", "subtitle": "", "start": "", "end": "",
                     "bullets": [], "notes": "", "evidence": []}
            if not doc.get("sections"):   # an entry in no section is on no resume
                doc["sections"] = model.default_sections([str(x) for x in (doc.get("settings") or {}).get("languages") or ["en"]])
            if doc.get("entries") is None:
                doc["entries"] = []
            doc["entries"].append(entry)
            self.store.save(doc)
        return new_id, self.state()

    def move_entry(self, entry_id: str, direction: int) -> dict:
        """Reorder the library itself (what ALL shows): swap with the neighbour in the same section."""
        with self.store.lock:
            doc, _ = self.store.load()
            entries = doc.get("entries") or []
            idx = next((i for i, e in enumerate(entries) if str(e.get("id")) == entry_id), None)
            if idx is None:
                raise KeyError(t("Entry {id} doesn't exist", id=entry_id))
            sec = str(entries[idx].get("section"))
            same = [i for i, e in enumerate(entries) if str(e.get("section")) == sec]
            k = same.index(idx) + (1 if direction > 0 else -1)
            if 0 <= k < len(same):
                j = same[k]
                a, b = entries[idx], entries[j]
                entries[idx] = b
                entries[j] = a
                self.store.save(doc)
        return self.state()

    def delete_entry(self, entry_id: str) -> dict:
        with self.store.lock:
            doc, _ = self.store.load()
            entries = doc.get("entries") or []
            for i in range(len(entries) - 1, -1, -1):
                if str(entries[i].get("id")) == entry_id:
                    del entries[i]
            for v in doc.get("subsets") or []:
                refs = v.get("entries") or []
                for i in range(len(refs) - 1, -1, -1):
                    if str(refs[i]) == entry_id:
                        del refs[i]
            self.store.save(doc)
        return self.state()

    def create_subset(self, copy_from: str | None, new_id: str | None, label: str | None = None) -> tuple[str, dict]:
        """A new job target. Copying ALL starts it with every entry ticked; a copy of a job keeps
        that job's section order, anything else starts from ALL's."""
        with self.store.lock:
            doc, _ = self.store.load()
            if not any(model.is_all(v) for v in doc.get("subsets") or []):
                self._add_all_subset(doc)
            subsets = doc["subsets"]
            existing = {i.casefold() for i in {str(v.get("id")) for v in subsets} | self.versions.ids()}   # a deleted subset's history keeps its id
            base_id = (new_id or "").strip() or model.next_subset_id(doc, self.versions.ids())
            if base_id == model.ALL_ID:
                raise ValueError(t("ALL is reserved for the full set"))
            vid, n = base_id, 2
            while vid.casefold() in existing:
                vid, n = f"{base_id}-{n}", n + 1
            src = model.get_subset(doc, copy_from) if copy_from else None
            if src is not None:
                v = to_plain(src)
                v["id"] = vid
                v["label"] = label or f"{v.get('label') or copy_from} (copy)"
                v.pop("posting", None)    # the postings stay with the job they were sent with
                v.pop("postings", None)
                if model.is_all(src):  # every entry ticked; the job writes its own headline
                    v["entries"] = [str(e.get("id")) for e in doc.get("entries") or []]
                    v["headline"] = ""
            else:
                v = {"id": vid, "label": label or vid, "lang": model.first_lang(doc), "template": "classic", "headline": "",
                     "entries": [], "layout": {}}
            if src is None or model.is_all(src):  # a new resume starts from ALL's section order
                v["sections"] = model.section_order(doc, model.get_subset(doc, model.ALL_ID))
            subsets.append(v)
            self.store.save(doc)
        return vid, self.state()

    def delete_subset(self, subset_id: str) -> dict:
        if subset_id == model.ALL_ID:
            raise ValueError(t("ALL (the full set) can't be deleted"))
        with self.store.lock:
            doc, _ = self.store.load()
            subsets = doc.get("subsets") or []
            for i in range(len(subsets) - 1, -1, -1):
                if str(subsets[i].get("id")) == subset_id:
                    del subsets[i]
            self.store.save(doc)
            self._prune_builds(doc)
        return self.state()

    def _prune_builds(self, doc: Any) -> None:
        """Drop preview builds of jobs that are gone (this one, and any left by a rename or an
        edit to the file). Exports are the user's and stay."""
        keep = {self._safe(str(v.get("id"))) for v in doc.get("subsets") or []} | {self._safe(model.ALL_ID)}
        if not self.build_root.is_dir():
            return
        for d in self.build_root.iterdir():
            if d.is_dir() and d.name.split("@", 1)[0] not in keep:
                shutil.rmtree(d, ignore_errors=True)

    # ---- rendering -----------------------------------------------------
    def _safe(self, name: str) -> str:
        """A build folder's name: plain letters only (the PDF tools take no others on every Windows), with a short mark
        when that isn't the whole id, so two ids never build in one folder. Exports carry the id itself (file_name)."""
        plain = versions.old_file_name(name)[:60]
        return plain if plain == name else f"{plain}-{fingerprint(name)[:6]}"

    def export_dir(self, doc: Any = None) -> Path:
        """Where exported PDFs go: settings.export_dir, inside the data folder unless it is a full path."""
        doc = doc if doc is not None else self.store.peek()
        return self.data_dir / str((doc.get("settings") or {}).get("export_dir") or "exports")

    def render(self, subset_id: str, lang: str | None = None, images: bool = True, pdf: bool = True) -> dict:
        """Render one subset. `lang` renders it in another language (same template and layout),
        e.g. to check that the Chinese bullets fit on one line; that build goes to its own folder.
        pdf=False only measures (pages, lines per bullet): faster, and no PDF or images."""
        doc, digest = self.store.load()
        subset = model.get_subset(doc, subset_id)
        if subset is None:
            raise KeyError(t("Subset {id} doesn't exist", id=subset_id))
        v = to_plain(subset)
        if lang:
            v["lang"] = lang
        build = self._safe(subset_id) + (f"@{self._safe(lang)}" if lang else "")
        args = (model.build_view(doc, v), str(subset.get("engine") or "latex"), build, images and pdf, pdf)
        try:
            result = self._render_view(*args)
        except OSError:   # deleted while it was set: its build folder went with it (_prune_builds)
            if model.get_subset(self.store.load()[0], subset_id) is None:
                raise KeyError(t("This subset no longer exists")) from None
            result = self._render_view(*args)   # deleted and brought back: the folder is made again
        return {**result,
                "subset": subset_id, "digest": digest}

    def render_version(self, subset_id: str, n: int, images: bool = True) -> dict:
        """Render version `n` of a subset as it was, whatever the file says now."""
        c = self._version(subset_id, n)["content"]
        d = versions.as_doc(c)
        view = model.build_view(d, d["subsets"][0])
        return {**self._render_view(view, str(c["subset"].get("engine") or "latex"), self._version_build(subset_id, n), images),
                "subset": subset_id, "version": n}

    def _version_build(self, subset_id: str, n: int) -> str:
        return f"{self._safe(subset_id)}@v{int(n)}"

    def _render_view(self, view: dict, engine: str, build: str, images: bool, pdf: bool = True) -> dict:
        build_dir = self.build_root / build
        result = get_renderer(engine).render(view, build_dir, pdf=pdf)
        pngs = []
        if images and result.ok and result.pdf:
            pngs = list(build_dir.glob("page-*.png"))
            pdf_time = result.pdf.stat().st_mtime
            if not (result.cached and len(pngs) == result.pages and all(p.stat().st_mtime >= pdf_time for p in pngs)):
                pngs = rasterize(result.pdf, build_dir, pages=result.pages)
        return {**result.to_json(), "lang": view["lang"], "missing": view["missing"], "images": len(pngs),
                "range": list(model.bullet_range(view["layout"])),
                "stamp": int(time.time() * 1000)}

    def bullet_report(self, result: dict, short: bool = False) -> list[dict]:
        """Bullets longer than the subset's most (`result["range"]`, model.bullet_range) and, with `short`, the
        ones shorter than its least (marked `short: True`), with the text, for people and for Claude."""
        doc, _ = self.store.load()
        lo, hi = result.get("range") or (model.LINE_MIN, model.LINE_MAX)
        out = []
        for eid, by_idx in (result.get("lines") or {}).items():
            e = model.get_item(doc, "entry", eid)
            if e is None:
                continue
            for idx, m in sorted(by_idx.items(), key=lambda kv: int(kv[0])):
                off = model.off_range(m, lo, hi)
                if off == "long" or (short and off == "short"):
                    b = (e.get("bullets") or [])[int(idx)]
                    out.append({"id": eid, "title": model.tr(e.get("title"), result["lang"]), "index": int(idx),
                                "lines": m["n"], "fill": m["fill"], "short": off == "short",
                                "text": model.bullet_text(b, result["lang"])})
        return out

    def meta_report(self, result: dict) -> list[dict]:
        """Entries whose lines under the title are out of order (2026-12-17: subtitle and tech keywords share one line). The line
        with the tech keywords (Classic: subtitle | tech; Modern, Timeline: tech · link) is held like a bullet: at
        least the Layout range's least and never past one line, whatever the range's most. Any other such line (a
        subtitle beside the title and dates, a link line) only never runs past one line: an education entry's
        subtitle is short by nature. An entry whose subtitle has no text in this language is not counted."""
        doc, _ = self.store.load()
        lo, _hi = result.get("range") or (model.LINE_MIN, model.LINE_MAX)
        out = []
        for eid, kinds in (result.get("meta") or {}).items():
            e = model.get_item(doc, "entry", eid)
            if e is None or "subtitle" in model.missing_text(e, result["lang"]).get("fields", []):
                continue
            for kind, m in kinds.items():
                long = m["n"] > 1 or m["fill"] > 1 + 1e-9
                short = kind == "tech" and m["fill"] < lo - 1e-9
                if long or short:
                    out.append({"id": eid, "title": model.tr(e.get("title"), result["lang"]), "kind": kind,
                                "lines": m["n"], "fill": m["fill"], "short": short and not long,
                                "text": model.tr(e.get("subtitle"), result["lang"]) or ""})
        return out

    def check(self, subset_id: str, langs: list[str], entry_ids: list[str] | None = None) -> dict:
        """What the window checks once an AI button's chat ends, never taking the AI's word for it (2026-12-17:
        a rewrite ended with "I didn't run the one-page check" and 4 bullets too short). In each language: the subset
        on one page (`ALL` may run longer) and, in `entry_ids` (every entry when None), each bullet within the
        Layout range. A bullet with no text in that language is shown in another one and is not counted.
        {"ok", "langs": [{lang, pages, bullets: [{id, title, index, fill, short}]}]}; ok None when a render failed."""
        doc, _ = self.store.load()
        subset = model.get_subset(doc, subset_id)
        if subset is None:
            raise KeyError(t("Subset {id} doesn't exist", id=subset_id))
        out, ok = [], True
        for lang in langs:
            r = self.render(subset_id, lang=lang, pdf=False)
            if not r["ok"]:
                return {"ok": None, "langs": []}
            bad = []
            for b in self.bullet_report(r, short=True):
                e = model.get_item(doc, "entry", b["id"])
                if (entry_ids is None or b["id"] in entry_ids) and b["index"] not in set(model.missing_text(e, lang).get("bullets", [])):
                    bad.append({k: b[k] for k in ("id", "title", "index", "fill", "short")})
            subs = [{k: x[k] for k in ("id", "title", "kind", "lines", "fill", "short")} for x in self.meta_report(r)
                    if entry_ids is None or x["id"] in entry_ids]
            pages = int(r.get("pages") or 0)
            over = pages > 1 and not model.is_all(subset)
            ok = ok and not over and not bad and not subs
            out.append({"lang": lang, "pages": pages, "over": over, "bullets": bad, "meta": subs})
        lo, hi = model.bullet_range(subset.get("layout"))
        return {"ok": ok, "langs": out, "range": [lo, hi], "full_set": model.is_all(subset)}

    def pdf_path(self, subset_id: str, n: int | None = None) -> Path:
        return self.build_root / (self._version_build(subset_id, n) if n else self._safe(subset_id)) / "main.pdf"

    def page_image(self, subset_id: str, page: int, n: int | None = None) -> Path | None:
        build_dir = self.build_root / (self._version_build(subset_id, n) if n else self._safe(subset_id))
        for p in build_dir.glob("page-*.png"):
            if int(p.stem.split("-")[-1]) == page:
                return p
        return None

    def export(self, subset_id: str, n: int | None = None) -> dict:
        """Copy the PDF (and its source) to the export folder: the subset now, or its version `n`
        (named <id>-v<n>, so it never replaces the current one)."""
        result = self.render_version(subset_id, n) if n else self.render(subset_id)
        if not result["ok"]:
            return result
        doc, _ = self.store.load()
        export_dir = self.export_dir(doc)
        export_dir.mkdir(parents=True, exist_ok=True)
        vname = self.versions.name(subset_id, n) if n else ""
        name = versions.file_name(subset_id) + ((f"-v{vname}" if vname else f"-copy-{int(n)}") if n else "")
        out_pdf = export_dir / f"{name}.pdf"
        shutil.copyfile(result["pdf"], out_pdf)
        exported = {"pdf": str(out_pdf)}
        if result.get("source"):
            src = Path(result["source"])
            out_src = export_dir / f"{name}{src.suffix}"
            shutil.copyfile(src, out_src)
            exported["source"] = str(out_src)
        return {**result, "exported": exported}

    # ---- a subset's versions (like commits: kept when the user says so) ----------
    def _subset_now(self, subset_id: str) -> tuple[Any, Any]:
        doc, _ = self.store.load()
        if subset_id == model.ALL_ID:
            raise ValueError(t("ALL (the full set) has no versions: it is what the subsets are made from"))
        sub = model.get_item(doc, "subset", subset_id)
        return doc, sub

    def _version(self, subset_id: str, n: int) -> dict:
        v = self.versions.get(subset_id, int(n))
        if v is None:
            raise KeyError(t("Version {n} doesn't exist", n=n))
        return v

    def subset_versions(self, subset_id: str) -> dict:
        """The versions, newest first, and where the subset stands now (None: it was deleted)."""
        doc, sub = self._subset_now(subset_id)
        vs = self.versions.all(subset_id)
        status = self.versions.status(subset_id, versions.content(doc, sub)) if sub is not None else None
        named = versions.names(vs)
        return {"subset": subset_id, "exists": sub is not None, "status": status,
                "versions": [versions.Versions.summary(v, named.get(v["n"])) for v in reversed(vs)]}

    def commit_subset(self, subset_id: str, note: str = "", sent: bool = False) -> dict:
        """Keep what the subset says now as a version (nothing new when it hasn't changed); `sent`: it goes out
        now, which is what gives it a number (resume/versions.py `names`)."""
        with self.store.lock:
            doc, sub = self._subset_now(subset_id)
            if sub is None:
                raise KeyError(t("Subset {id} doesn't exist", id=subset_id))
            v, created = self.versions.commit(subset_id, versions.content(doc, sub), note, sent=sent)
        return {**self.subset_versions(subset_id), "made": versions.Versions.summary(v, self.versions.name(subset_id, v["n"])),
                "created": created}

    def set_version_note(self, subset_id: str, n: int, note: str) -> dict:
        self.versions.set_note(subset_id, int(n), note)
        return self.subset_versions(subset_id)

    def compare_versions(self, subset_id: str, n: int, against: int | None = None) -> dict:
        """What changed from version `n` to version `against`, or to now when it's left out;
        with n = 0, everything in `against` (or now) counts as added."""
        old = self._version(subset_id, n)["content"] if n else None
        if against:
            new = self._version(subset_id, against)["content"]
        else:
            doc, sub = self._subset_now(subset_id)
            if sub is None:
                raise KeyError(t("Subset {id} doesn't exist", id=subset_id))
            new = versions.content(doc, sub)
        return {"from": n, "to": against, "items": versions.compare(old, new)}

    def restore_impact(self, subset_id: str, n: int) -> dict:
        doc, _ = self._subset_now(subset_id)
        return versions.impact(doc, self._version(subset_id, n)["content"])

    def restore_version(self, subset_id: str, n: int) -> dict:
        """Make the subset say what version `n` said. What it says now is kept as a version first
        (if it isn't one already), so going back can itself be undone."""
        c = self._version(subset_id, n)["content"]
        with self.store.lock:
            doc, sub = self._subset_now(subset_id)
            if sub is not None:
                name = self.versions.name(subset_id, n)
                self.versions.commit(subset_id, versions.content(doc, sub), t("Before going back to v{n}", n=name) if name
                                     else t("Before going back to the copy of {date}", date=str(self._version(subset_id, n).get("at") or "")[:16].replace("T", " ")), auto=True)
            versions.restore(doc, c)
            self.store.save(doc)
        return self.state()
