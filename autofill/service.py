"""Per data file: the user's sites, and per site the local copy of its profile, what the site said at
the last sync, the recorded read route, which resume subset it is compared with, and how pushing
went. Kept in `resume-studio-data/autofill/` next to the data file (personal data: git-ignored like the rest of
`resume-studio-data`)."""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from resume import model
from resume.service import Studio

from . import facts as facts_mod, profile, recipe, route, sites, sync
from .sites import Site
from core.atomic import replace as atomic_replace
from core.store import fingerprint

APPLY_STATES = ("doing", "done", "failed", "skipped")
SITE_FIELDS = ("name", "home", "lang", "notes")   # what the user can change on any site in the list
# an address that names one resume (resumeId=…, cvId=…): never a site's account page (sites.py `Site.account`)
ACCOUNT_ID = re.compile(r"[?&#/](resume_?id|cv_?id|resume_?no)=", re.I)


class Autofill:
    def __init__(self, studio: Studio):
        self.studio = studio
        self.root = studio.store.state_dir / "autofill"
        self.lock = threading.RLock()
        self.facts = facts_mod.Facts(self.root)   # the user's applicant details (申请人信息), shared by every site
        try:
            self.migrate_taken_in()
        except (OSError, ValueError):
            pass
        # the tracker's companies (jobhunt), id -> company: a company's 网申 profile takes its name, address, system
        # and subset from there. Set by the app once the tracker exists; none until then.
        self.companies: Callable[[], dict[str, dict]] = lambda: {}
        # a platform's logo (jobhunt keeps them): its address for the window, "" for none; and a call that looks for
        # the logos still missing, made when a site is added or its address changes. Set by the app like `companies`.
        self.logo_url: Callable[[str, str], str] = lambda site_id, home: ""   # (site, its address now)
        self.want_logos: Callable[[], None] = lambda: None

    def _path(self, site_id: str) -> Path:
        return self.root / f"{site_id}.json"

    # ---- the user's sites (`sites.json`; a file that never chose has the DEFAULT ones) -----------
    def _records(self) -> list[dict]:
        try:
            data = json.loads((self.root / "sites.json").read_text(encoding="utf-8"))
            return [r for r in data.get("sites") or [] if isinstance(r, dict)]
        except (OSError, ValueError, AttributeError):
            return [{"id": p, "preset": p} for p in sites.DEFAULT]

    def _write_records(self, recs: list[dict]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / "sites.tmp"
        tmp.write_text(json.dumps({"sites": recs}, ensure_ascii=False, indent=1), encoding="utf-8")
        atomic_replace(tmp, self.root / "sites.json")

    def _companies(self) -> dict[str, dict]:
        try:
            return self.companies() or {}
        except Exception:   # noqa: BLE001 — the tracker unreadable: platforms still work
            return {}

    def sites(self) -> list[Site]:
        with self.lock:
            cs = self._companies() if any(r.get("kind") == "company" for r in self._records()) else {}
            return [s for s in (sites.build(r, cs) for r in self._records()) if s is not None]

    def company_site(self, company_id: str) -> Site | None:
        return next((s for s in self.sites() if s.kind == "company" and s.company == company_id), None)

    def add_company_site(self, company_id: str) -> Site:
        """A copy of the user's profile on a company's careers site (its 网申 resume), kept like a platform's. One per
        company; one added before (and taken off the list) comes back with what was read there."""
        with self.lock:
            c = self._companies().get(company_id)
            if c is None:
                raise KeyError(company_id)
            if not sites.valid_home(str(c.get("site") or "")):
                raise ValueError("company-site")
            recs = self._records()
            have = next((r for r in recs if r.get("kind") == "company" and r.get("company") == company_id), None)
            if have is None:
                sid = "co-" + re.sub(r"[^a-z0-9]+", "-", company_id.lower()).strip("-")
                rec = {"id": sid, "kind": "company", "company": company_id}
                gone = self.root / f"{sid}.json"
                old = {}
                try:
                    old = json.loads(gone.read_text(encoding="utf-8")).get("site_rec") or {}
                except (OSError, ValueError, AttributeError):
                    pass
                rec.update({k: v for k, v in old.items() if k in ("sections", "basics", "limits", "lacks", "learned", "learned_from", "notes", "lang")})
                recs.append(rec)
                self._write_records(recs)
                site = sites.build(rec, self._companies())
                if site is not None and not site.learned:
                    self._share_shape(site)
            site = self.company_site(company_id)
            if site is None:
                raise ValueError("company-site")
            return site

    def _share_shape(self, site: Site) -> None:
        """A company site on a recruiting system another learned site runs on starts with what was learned there
        (its sections, fields and limits); one just learned passes what it found to the unlearned ones on its system."""
        if site.kind != "company" or not site.system:
            return
        recs = self._records()
        cs = self._companies()
        on = [(r, sites.build(r, cs)) for r in recs if r.get("kind") == "company"]
        same = [(r, s) for r, s in on if s is not None and s.id != site.id and s.system.lower() == site.system.lower()]
        changed = False
        if site.learned:
            for r, s in same:
                if not s.learned or s.learned_from:   # never one that read itself
                    r.update(sections=site.sections, basics=site.basics, limits=site.limits, lacks=site.lacks,
                             learned=True, learned_from=site.id)
                    changed = True
        else:
            src = next((s for _, s in same if s.learned and not s.learned_from), None) \
                or next((s for _, s in same if s.learned), None)
            mine = next((r for r in recs if r.get("id") == site.id), None)
            if src is not None and mine is not None:
                mine.update(sections=src.sections, basics=src.basics, limits=src.limits, lacks=src.lacks,
                            learned=True, learned_from=src.id)
                changed = True
        if changed:
            self._write_records(recs)

    def site(self, site_id: str) -> Site | None:
        return next((s for s in self.sites() if s.id == site_id), None)

    def presets(self) -> list[dict]:
        """The sites Resume Studio has a guide for, and whether the list has them already."""
        have = {str(r.get("preset") or "") for r in self._records()}
        return [{"id": p.id, "name": p.name, "home": p.home, "lang": p.lang, "added": p.id in have}
                for p in sites.PRESETS.values()]

    def add_site(self, *, preset: str = "", name: str = "", home: str = "", lang: str = "", notes: str = "") -> Site:
        with self.lock:
            recs = self._records()
            taken = {str(r.get("id")) for r in recs} | {"chat", "sites"}   # those are routes of their own
            on_list = [s for s in (sites.build(r) for r in recs if r.get("kind") != "company") if s]
            if preset:
                if preset not in sites.PRESETS:
                    raise ValueError(f"unknown preset {preset!r}")
                there = next((s for s in on_list if s.preset == preset), None)
                base = preset
            else:
                home = home.strip()
                if "://" not in home and "." in home:
                    home = "https://" + home
                if not sites.valid_home(home):
                    raise ValueError("home")
                there = next((s for s in on_list if _same_home(s.home, home)), None)
                base = sites.slug(name, home)
            if there is not None:
                return there   # a second press, or the same address again: the site that is there
            sid, n = base, 2
            # a site removed earlier keeps its read and ticks under its id: adding it again brings them back
            while sid in taken:
                sid, n = f"{base}-{n}", n + 1
            rec: dict[str, Any] = {"id": sid}
            if preset:
                rec["preset"] = preset
            for k, v in (("name", name), ("home", home), ("lang", lang), ("notes", notes)):
                if v.strip():
                    rec[k] = v.strip()
            recs.append(rec)
            self._write_records(recs)
            return sites.build(rec)

    def edit_site(self, site_id: str, **fields: str) -> Site:
        with self.lock:
            recs = self._records()
            rec = next((r for r in recs if r.get("id") == site_id), None)
            if rec is None:
                raise KeyError(site_id)
            for k, v in fields.items():
                if k not in SITE_FIELDS or v is None:
                    continue
                if rec.get("kind") == "company" and k in ("name", "home"):
                    continue   # the company's own: changed on its page
                if rec.get("kind") == "company":
                    v = str(v).strip()
                    if v:
                        rec[k] = v
                    else:
                        rec.pop(k, None)
                    continue
                v = str(v).strip()
                if k == "home" and v:
                    if "://" not in v and "." in v:
                        v = "https://" + v
                    if not sites.valid_home(v):
                        raise ValueError("home")
                preset = sites.PRESETS.get(str(rec.get("preset") or ""))
                if not v and (preset is None and k == "home"):
                    raise ValueError("home")
                if v and not (preset is not None and getattr(preset, k, None) == v):
                    rec[k] = v
                else:
                    rec.pop(k, None)   # back to the preset's own
            self._write_records(recs)
            return sites.build(rec, self._companies() if rec.get("kind") == "company" else None)

    def remove_site(self, site_id: str) -> None:
        """Off the list. What was read there stays in its file, for when it comes back (a company's site keeps
        what was learned about it there too: adding it again brings it back)."""
        with self.lock:
            recs = self._records()
            rec = next((r for r in recs if r.get("id") == site_id), None)
            if rec is None:
                raise KeyError(site_id)
            if rec.get("kind") == "company":
                self.save(site_id, site_rec={k: v for k, v in rec.items() if k not in ("id", "kind", "company")})
            self._write_records([r for r in recs if r.get("id") != site_id])

    def move_site(self, site_id: str, index: int) -> None:
        with self.lock:
            recs = self._records()
            rec = next((r for r in recs if r.get("id") == site_id), None)
            if rec is None:
                raise KeyError(site_id)
            recs.remove(rec)
            recs.insert(max(0, min(index, len(recs))), rec)
            self._write_records(recs)

    def learn(self, site: Site, shape: Any) -> tuple[Site, list[str]]:
        """What a read found out about a site the user added: its sections, fields and limits."""
        if site.preset or shape is None:
            return site, []
        if not isinstance(shape, dict):
            return site, ["`site` must be an object"]
        errs = []
        secs = shape.get("sections")
        if not isinstance(secs, list) or not all(s in sites.ALL_SECTIONS for s in secs):
            errs.append(f"`site.sections` must list which of {', '.join(sites.ALL_SECTIONS)} the site has")
        basics = shape.get("basics", [])
        if not isinstance(basics, list) or not all(b in profile.BASICS for b in basics):
            errs.append(f"`site.basics` must list which of {', '.join(profile.BASICS)} the site has")
        limits = shape.get("limits") or {}
        if not isinstance(limits, dict) or not all(isinstance(v, int) and v > 0 for v in limits.values()):
            errs.append('`site.limits` must map "section.field" to a number of characters')
        lacks = shape.get("lacks") or {}
        if not isinstance(lacks, dict) or not all(s in profile.FIELDS and isinstance(fs, list) for s, fs in lacks.items()):
            errs.append("`site.lacks` must map a section to the fields it has no place for")
        account = str(shape.get("account") or "").strip()
        if account and not (sites.valid_home(account) and site.owns(account)):
            errs.append("`site.account` must be an address on this site: the page that lists the user's resumes")
        elif account and ACCOUNT_ID.search(account):
            errs.append("`site.account` is one resume's own page (its address names the resume): send the page that "
                        "lists all of the user's resumes (个人中心 / 简历管理)")
        if errs:
            return site, errs
        with self.lock:
            recs = self._records()
            rec = next((r for r in recs if r.get("id") == site.id), None)
            if rec is None:
                return site, []
            rec.update(sections=secs, basics=basics, limits={str(k): v for k, v in limits.items()},
                       lacks={s: [str(f) for f in fs] for s, fs in lacks.items()}, learned=True)
            if account:
                rec["account"] = account
            rec.pop("learned_from", None)   # read on the site itself now
            self._write_records(recs)
            out = sites.build(rec, self._companies() if rec.get("kind") == "company" else None) or site
            self._share_shape(out)
            return out, []

    def load(self, site_id: str) -> dict:
        with self.lock:
            try:
                return json.loads(self._path(site_id).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}

    def save(self, site_id: str, **fields: Any) -> dict:
        with self.lock:
            st = {**self.load(site_id), **fields}
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self._path(site_id).with_suffix(".tmp")
            tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
            atomic_replace(tmp, self._path(site_id))
            return st

    # ---- which resume, in which language ------------------------------------------
    def target(self, site: Site, st: dict | None = None) -> tuple[Any, str]:
        """(subset, lang) for this site: the user's choice, else ALL in the site's usual language."""
        st = self.load(site.id) if st is None else st
        doc = self.studio.store.peek()   # only read
        chosen = st.get("subset_id") or st.get("version_id")   # version_id: saved before subsets were named
        if site.kind == "company":
            # what goes to the company is the subset its page says ("Filled from"), the one "Mark as sent" keeps
            chosen = str((self._companies().get(site.company) or {}).get("subset") or "") or chosen
        subset = model.get_subset(doc, str(chosen or model.ALL_ID))
        if subset is None:
            subset = model.get_subset(doc, model.ALL_ID)
        langs = [str(x) for x in (doc.get("settings") or {}).get("languages") or [model.first_lang(doc)]]
        lang = str(st.get("lang") or "")
        if lang not in langs:
            lang = next((x for x in langs if x == site.lang or x.split("-")[0] == site.lang), langs[0])
        return subset, lang

    def desired(self, site: Site, st: dict | None = None) -> dict:
        doc = self.studio.store.peek()   # only read
        subset, lang = self.target(site, st)
        return profile.desired(doc, subset, lang, site)

    # ---- the local copy and its sync with the site ----------------------------------
    def copies(self, site_id: str, st: dict | None = None) -> tuple[dict | None, dict | None]:
        """(base, local). A file from before the local copy existed has only what was last read."""
        st = self.load(site_id) if st is None else st
        if st.get("base") is None and st.get("current"):
            m = sync.merge(None, None, st["current"])
            st = self.save(site_id, base=m["base"], local=m["local"])
        return st.get("base"), st.get("local")

    def _limits(self, site: Site, it: dict) -> None:
        for f in it["fields"]:
            lim = site.limits.get(f"{it['section']}.{f['name']}")
            if lim:
                f["limit"], f["over"] = lim, len(f["to"] or "") > lim

    def pending(self, site: Site, st: dict | None = None) -> list[dict]:
        st = self.load(site.id) if st is None else st
        base, local = self.copies(site.id, st)
        ticks = st.get("ticks") or {}
        applied = st.get("applied") or {}
        out = sync.pending(base, local) + self._form_pending(site, st, base) + self._attachment_pending(site, st, base)
        for it in out:
            it["checked"] = bool(ticks.get(it["id"], it.pop("tick", True)))
            self._limits(site, it)
            self._unfit(it)
            if it["id"] in applied:
                it["applied"] = applied[it["id"]]
            it["via"] = recipe.via(site, st, it)   # by a recorded recipe (no AI), or by the AI
        return out

    @staticmethod
    def _unfit(it: dict) -> None:
        """What a site can't take: a date nobody can read (2024-13), a new entry with neither a title nor a place."""
        if it["op"] == "remove":
            return
        if it["op"] == "add" and it["section"] in ("experience", "education", "projects", "awards"):
            it["empty"] = it.get("label") == "—"
        for f in it["fields"]:
            if f["name"] in ("start", "end", "date") and it["section"] != "form" and not profile.readable_date(str(f.get("to") or "")):
                f["bad_date"] = True

    # ---- the personal-information part: what the user's applicant details say it should hold ----------------
    def _company_name(self, site: Site) -> str:
        return str((self._companies().get(site.company) or {}).get("name") or site.name) if site.kind == "company" else site.name

    def form_target(self, site: Site, label: str, st: dict | None = None, doc: dict | None = None) -> dict:
        """Which of the user's facts answers this site's field, and what it says here:
        {"to" (a field's id, a resume key, "relatives", "" for none), "how" ("set": recorded for this site, by the AI
        or the user; "auto": by the field's wording; "site": an answer for this site only; "none"), "rule",
        "value", "field" (the field it is, or None)}. A recorded match wins over the wording."""
        st = self.load(site.id) if st is None else st
        if doc is None:
            doc = self.studio.store.peek()   # only read
        _, lang = self.target(site, st)
        m = (st.get("form_map") or {}).get(label) or {}
        if "value" in m:
            return {"to": "", "how": "site", "rule": None, "value": str(m["value"]), "field": None}
        to, how = (str(m.get("to") or ""), "set") if m.get("to") else (self.facts.match(label), "auto")
        if not to:
            return {"to": "", "how": "none", "rule": None, "value": "", "field": None}
        raw, f = self.facts.value_of(to, company_id=site.company, company_name=self._company_name(site), lang=lang, doc=doc)
        rule = m.get("rule") if how == "set" else None
        return {"to": to, "how": how, "rule": rule, "value": facts_mod.apply_rule(raw, rule), "field": f}

    def form_answer(self, site: Site, label: str, st: dict | None = None) -> tuple[str, dict | None]:
        """(what this site's field should say, the field it comes from). `label` may also name a field of the user's
        own (`type --fact "<field>"`)."""
        t = self.form_target(site, label, st)
        if t["how"] == "none":
            f = next((x for x in self.facts.fields() if x["id"] == label), None) or self.facts.find(label)
            if f is not None:
                return self.form_answer(site, label, {**(st or self.load(site.id)), "form_map": {label: {"to": f["id"]}}})
        return t["value"], t["field"]

    def form_fields(self, site: Site, st: dict | None = None) -> list[dict]:
        """Every field of the site's personal part, in the site's order: what it shows, which fact answers it and
        what that says here (a sensitive one masked); `state` "ok", "unmatched" (no fact answers it yet) or
        "unanswered" (its fact has no answer yet)."""
        st = self.load(site.id) if st is None else st
        base, _ = self.copies(site.id, st)
        form = (base or {}).get("form")
        if not isinstance(form, dict):
            return []
        doc = self.studio.store.peek()   # only read
        out = []
        for label, now in form.items():
            t = self.form_target(site, label, st, doc)
            f = t["field"] or {}
            secret = bool(f.get("sensitive"))
            hide = lambda s: ("•" * min(len(s), 8)) if secret and s else s   # noqa: E731
            out.append({"label": label, "now": hide(str(now or "")), "to": t["to"], "how": t["how"], "rule": t["rule"],
                        "field_name": f.get("name", ""), "derived": bool(f.get("derived")), "sensitive": secret, "value": hide(t["value"]),
                        "state": "unmatched" if t["how"] == "none" else "ok" if t["value"] else "unanswered"})
        return out

    def set_form_map(self, site_id: str, label: str, entry: dict | None) -> dict:
        """Record which fact answers a site's field (`{"to": id, "rule"?}`), an answer for this site only
        (`{"value"}`), or forget it (None: back to matching by wording)."""
        label = str(label or "").strip()
        if not label:
            raise ValueError("no field")
        clean: dict | None = None
        if entry is not None:
            if "value" in entry:
                clean = {"value": str(entry["value"] or "").strip()}
            else:
                to = str(entry.get("to") or "").strip()
                known = {f["id"] for f in self.facts.fields()} | set(facts_mod.DERIVED) | {"relatives"}
                if to not in known and not to.startswith("fresh:"):
                    raise ValueError(f"no field “{to}”")
                clean = {"to": to}
                rule = entry.get("rule")
                if rule:
                    if rule.get("as"):
                        clean["rule"] = {"as": {str(k): str(v) for k, v in dict(rule["as"]).items()}}
                    elif rule.get("op") in facts_mod.RULE_OPS:
                        clean["rule"] = {k: str(rule[k]) for k in ("op", "than", "yes", "no") if rule.get(k) is not None}
                    else:
                        raise ValueError(f"a rule's op is one of {', '.join(facts_mod.RULE_OPS)}")
        with self.lock:
            st = self.load(site_id)
            fm = dict(st.get("form_map") or {})
            if clean is None:
                fm.pop(label, None)
            else:
                fm[label] = clean
            return self.save(site_id, form_map=fm)

    def migrate_taken_in(self) -> None:
        """An older version took a site's own wordings in as fields of the user's (成绩, 分数, 英语考试…). Their
        answers move to the site they came from as that site's own answer; the fields go (`Facts.fields` skips them)."""
        raw = self.facts._raw()
        done = raw.get("migrated") or []
        if "site-wordings" in done:
            return
        for f in raw.get("fields") or []:
            if not isinstance(f, dict) or str(f.get("id")) in facts_mod.PRESETS or not f.get("seen_on") or not f.get("value"):
                continue
            for sid in f["seen_on"]:
                st = self.load(sid)
                if st and str(f.get("name")) not in (st.get("form_map") or {}):
                    self.set_form_map(sid, str(f["name"]), {"value": f["value"]})
        raw = self.facts._raw()
        raw["fields"] = [f for f in raw.get("fields") or [] if isinstance(f, dict) and (str(f.get("id")) in facts_mod.PRESETS or not f.get("seen_on"))]
        raw["migrated"] = [*done, "site-wordings"]
        self.facts._write(raw)

    def _form_pending(self, site: Site, st: dict, base: dict | None) -> list[dict]:
        """A change per field of the site's personal part whose answer the user gave and the site doesn't hold (only
        for what a read saw: the site's own labels). A value pushed once and shown by the site in its own wording
        (中共党员 → 中国共产党党员) is the same answer, not a change again."""
        form = (base or {}).get("form")
        if not isinstance(form, dict):
            return []
        pushed = st.get("form_pushed") or {}
        doc = self.studio.store.peek()   # only read
        out = []
        for label, now in form.items():
            t = self.form_target(site, label, st, doc)
            want, f = t["value"], t["field"]
            if not want or self.facts.same(want, now):
                continue
            p = pushed.get(label) or {}
            if p.get("site") is not None and self.facts.same(p.get("want", ""), want) and self.facts.same(p["site"], now):
                continue
            secret = bool(f and f.get("sensitive"))
            hide = lambda s: ("•" * min(len(s), 8)) if secret and s else s   # noqa: E731
            out.append({"id": f"form.{label}", "op": "update" if now else "add", "section": "form", "item": label,
                        "label": label, "fact": (f or {}).get("id"), "sensitive": secret,
                        "fields": [{"name": label, "from": hide(now), "to": hide(want)}]})
        return out

    # ---- the attached resume file: the PDF of the subset this site gets, in its language ------------------
    FILE_WORD = {"zh": "简历", "ja": "履歴書", "ko": "이력서", "de": "Lebenslauf", "fr": "CV", "es": "CV"}

    def attachment_want(self, site: Site, st: dict | None = None) -> dict:
        """What the site's attachment should be: {"subset", "lang", "key" (the PDF's content: changes when the resume
        does), "name" (姓名_简历.pdf)}."""
        doc = self.studio.store.peek()   # only read
        subset, lang = self.target(site, st)
        v = dict(subset)
        v["lang"] = lang
        key = fingerprint(model.build_view(doc, v))
        who = model.tr((doc.get("profile") or {}).get("name"), lang).strip() or "resume"
        word = self.FILE_WORD.get(lang.split("-")[0], "Resume")
        name = re.sub(r'[\\/:*?"<>|]+', "", f"{who}_{word}.pdf".replace(" ", "_"))
        return {"subset": str(subset.get("id")), "lang": lang, "key": key, "name": name}

    def make_attachment(self, site: Site) -> Path:
        """The PDF to attach on this site, laid out now, in the data folder's exports (`attachments/<site>/`): the
        browser uploads only files from the data folder, and the user finds what went up there."""
        want = self.attachment_want(site)
        res = self.studio.render(want["subset"], want["lang"], images=False)
        if not res.get("ok") or not res.get("pdf"):
            raise RuntimeError(f"the resume didn't lay out as a PDF: {'; '.join(map(str, res.get('errors') or [])) or 'no PDF'}")
        doc, _ = self.studio.store.load()
        out = self.studio.data_dir / str((doc.get("settings") or {}).get("export_dir") or "exports") / "attachments" / site.id
        out.mkdir(parents=True, exist_ok=True)
        for old in out.glob("*.pdf"):   # one file a site: never an older one to pick by mistake
            if old.name != want["name"]:
                old.unlink(missing_ok=True)
        path = out / want["name"]
        shutil.copyfile(res["pdf"], path)
        return path

    def _attachment_pending(self, site: Site, st: dict, base: dict | None) -> list[dict]:
        """The resume file goes up when the site has an attachment slot (its read says what is attached) and holds none,
        or the resume changed since Resume Studio attached it. A file the user attached themselves is offered to be
        replaced, unticked."""
        if not isinstance((base or {}).get("attachment"), str):
            return []
        now = base["attachment"]
        try:
            want = self.attachment_want(site, st)
        except Exception:   # noqa: BLE001 — a resume that can't be laid out: nothing to attach yet
            return []
        sent = st.get("attachment_sent") or {}
        if now and sent.get("key") == want["key"]:
            return []
        return [{"id": "attachment", "op": "update" if now else "add", "section": "attachment", "item": "attachment",
                 "label": want["name"], "tick": not now or bool(sent),
                 "fields": [{"name": "attachment", "from": now, "to": want["name"]}]}]

    def reference(self, site: Site, local: dict | None, st: dict) -> dict:
        """What the chosen resume subset says, next to the local copy: per item the fields the resume
        words differently, the resume's entries the copy lacks, and its skills not there yet."""
        if local is None:
            return {"items": {}, "basics": {}, "missing": [], "skills": [], "skipped": []}
        want = self.desired(site, st)
        items = local.get("items") or []
        m = sync.match(items, [{"section": w["section"], "fields": w["fields"]} for w in want["items"]])
        per: dict[str, dict] = {}
        missing = []
        for j, w in enumerate(want["items"]):
            if j not in m:
                missing.append({"key": w["key"], "section": w["section"], "label": w["label"], "fields": w["fields"]})
                continue
            it = items[m[j]]
            diff = {k: v for k, v in w["fields"].items() if v and not profile.same(k, v, str(it["fields"].get(k) or ""))}
            per[it["id"]] = {"key": w["key"], "fields": diff}
        basics = {k: v for k, v in want["basics"].items()
                  if v and not profile.same(k, v, str((local.get("basics") or {}).get(k) or ""))}
        have = {s.lower() for s in local.get("skills") or []}
        # the resume's entries the site has no section for: said in the window, never dropped without a word
        # (拼多多, 2026-11-30: the projects and internships were simply not there)
        return {"items": per, "basics": basics, "missing": missing, "skills": [s for s in want["skills"] if s.lower() not in have],
                "skipped": want.get("skipped") or []}

    @staticmethod
    def _paused(err: Any) -> bool:
        """A refusal while the user had the tab (core/handoff.py), recorded as a failed check before 2026-11-30: the
        check only waited, and the text is an instruction to the AI. Never shown as a failure."""
        return isinstance(err, str) and err.startswith("paused: the user ")

    def _checked(self, st: dict) -> tuple[dict | None, str | None]:
        """The last check and the broken route as the window shows them, without such a refusal."""
        lc, broken = st.get("last_check"), st.get("route_broken")
        if lc and self._paused(lc.get("error")):
            lc = {k: v for k, v in lc.items() if k != "error"}
        return lc, None if self._paused(broken) else broken

    def view(self, site: Site) -> dict:
        st = self.load(site.id)
        subset, lang = self.target(site, st)
        base, local = self.copies(site.id, st)
        st = self.load(site.id)
        r = st.get("route")
        last_check, broken = self._checked(st)
        return {"site": site.public(), "subset_id": str(subset.get("id")), "lang": lang,
                "local": local, "base": base, "synced": base is not None, "synced_at": st.get("synced_at") or st.get("read_at"),
                "conflicts": st.get("conflicts") or {}, "notes": st.get("notes") or [],
                "last_check": last_check, "checking": st.get("checking"),
                "route": {"recorded": bool(r), "pages": len((r or {}).get("pages") or []), "covers": route.covers(r),
                          "at": st.get("route_at"), "broken": broken},
                "recipes": sorted((st.get("recipes") or {}).keys()), "recipe_broken": st.get("recipe_broken") or {},
                "pending": self.pending(site, st), "reference": self.reference(site, local, st), "form_fields": self.form_fields(site, st),
                "signed_out": bool(st.get("signed_out")), "read_chat": st.get("read_chat"),
                "apply_chat": st.get("apply_chat"), "applying": st.get("applying") or [], "applied": st.get("applied") or {}}

    def summary(self) -> list[dict]:
        out = []
        for site in self.sites():
            st = self.load(site.id)
            pend = [p for p in self.pending(site, st) if p["checked"]] if st.get("base") or st.get("current") else None
            out.append({**site.public(), "synced_at": st.get("synced_at") or st.get("read_at"), "signed_out": bool(st.get("signed_out")),
                        "changes": len(pend) if pend is not None else None, "conflicts": len(st.get("conflicts") or {}),
                        "check_error": (self._checked(st)[0] or {}).get("error") or "",
                        "logo_url": "" if site.kind == "company" else self.logo_url(site.id, site.home)})
        return out

    # ---- a fresh read of the site comes in (by the route, or from Claude) ---------------
    def take_reading(self, site: Site, reading: dict, scope: list[str] | None, mode: str) -> dict:
        reading = {**reading, "items": [{**i, "fields": _dates(i.get("fields") or {})} for i in reading.get("items") or []]}
        with self.lock:
            st = self.load(site.id)
            base, local = self.copies(site.id, st)
            m = sync.merge(base, local, reading, scope)
            # a value pushed: what the site now shows for it is its own wording of the same answer
            pushed = dict(st.get("form_pushed") or {})
            for label, p in pushed.items():
                if p.get("site") is None and label in (reading.get("form") or {}):
                    p["site"] = reading["form"][label]
            # an unsettled conflict stays while neither side moved on
            old = st.get("conflicts") or {}
            keep = {}
            for k, c in old.items():
                if k in m["conflicts"]:
                    continue
                if _value(m["local"], k) == c.get("local") and _value(m["base"], k) == c.get("site"):
                    keep[k] = c
            conflicts = {**keep, **m["conflicts"]}
            now = time.time()
            check = {"at": now, "mode": mode, "synced": m["synced"], "conflicts": len(m["conflicts"]), "notes": m["notes"]}
            self.save(site.id, base=m["base"], local=m["local"], conflicts=conflicts, notes=m["notes"], synced_at=now,
                      last_check=check, signed_out=False, checking=None, route_broken=None, form_pushed=pushed,
                      current={**reading, "url": reading.get("url", "")})
            return check

    def check_failed(self, site: Site, err: str, signed_out: bool = False, sign_in: str = "") -> None:
        """A check that didn't read the site. `sign_in`: what was known of the sign-in then ("in", "out", "unknown",
        "" for a failure before the page was read): "unknown" lets the window offer to sign in and check again
        before recording the route anew."""
        self.save(site.id, checking=None, signed_out=signed_out or self.load(site.id).get("signed_out", False),
                  last_check={"at": time.time(), "mode": "route", "error": err, "signed_out": signed_out,
                              "sign_in": "out" if signed_out else sign_in},
                  route_broken=None if signed_out else err)

    def set_current(self, site: Site, data: Any) -> tuple[dict, list[str]]:
        """What Claude read (`browser.py profile`): the whole profile, into the local copy."""
        if isinstance(data, dict) and "site" in data:
            site, errs = self.learn(site, data.get("site"))
            if errs:
                return {}, errs
        elif not site.preset and not site.learned:
            return {}, ["this site is new to Resume Studio: add `site` (its sections, basics, limits, lacks) to the JSON"]
        cur, errs = profile.validate_current(data, site)
        if errs:
            return {}, errs
        return self.take_reading(site, cur, None, "claude"), []

    def set_route(self, site: Site, data: Any) -> tuple[dict, list[str]]:
        if isinstance(data, dict) and data.get("site") is not None:
            site, errs = self.learn(site, data.get("site"))
            if errs:
                return {}, errs
        r, errs = route.validate(data, site)
        if errs:
            return {}, errs
        self.save(site.id, route=r, route_at=time.time(), route_broken=None)
        return r, []

    def set_recipe(self, site: Site, key: str, data: Any) -> tuple[dict, list[str]]:
        """A write recipe Claude recorded (`browser.py recipe`): checked, then kept next to the read route."""
        r, errs = recipe.validate(data, site, key)
        if errs:
            return {}, errs
        with self.lock:
            st = self.load(site.id)
            broken = {k: v for k, v in (st.get("recipe_broken") or {}).items() if k != key}
            self.save(site.id, recipes={**(st.get("recipes") or {}), key: r}, recipe_broken=broken)
        return r, []

    def recipe_failed(self, site: Site, change: dict, e: "recipe.RecipeFailed") -> None:
        """A recipe the site no longer fits (or whose save the site doesn't show) is broken: the next push of that kind
        goes to the AI, which records it anew. A value the site has no option for leaves the recipe as it is."""
        if e.kind not in ("broken", "verify"):
            return
        with self.lock:
            st = self.load(site.id)
            broken = dict(st.get("recipe_broken") or {})
            for k in recipe.keys_of(change):
                broken[k] = {"error": str(e) + (f" ({e.detail})" if e.detail else ""), "step": e.step, "what": e.what,
                            "at": time.time()}
            self.save(site.id, recipe_broken=broken)

    # ---- the user's edits to the local copy --------------------------------------------
    def edit(self, site: Site, op: dict) -> dict:
        """One change to the local copy: set a field, add / remove / restore an item, settle a conflict,
        take the resume's wording, undo a pending change."""
        with self.lock:
            st = self.load(site.id)
            base, local = self.copies(site.id, st)
            if local is None:
                raise ValueError("check for updates first: there is no local copy yet")
            local = sync.clean(local)
            conflicts = dict(st.get("conflicts") or {})
            kind = op.get("op")
            item = str(op.get("item") or "")
            field = str(op.get("field") or "")
            find = lambda: next((i for i in local["items"] if i["id"] == item), None)   # noqa: E731
            if kind == "set":
                value = str(op.get("value") if op.get("value") is not None else "")
                # typed over: the user's answer to its conflict. The same text saved again (a save that came late)
                # answers nothing, so the conflict stays for the user to see
                if item == "basics":
                    if local["basics"].get(field, "") != value:
                        conflicts.pop(f"basics.{field}", None)
                    local["basics"][field] = value
                elif item == "skills":
                    local["skills"] = [s.strip() for s in value.split("\n") if s.strip()]
                else:
                    it = find()
                    if it is None:
                        raise KeyError(item)
                    if field not in site.fields(it["section"]):
                        raise ValueError(f"{field} isn't a field of {it['section']} on {site.name}")
                    if it["fields"].get(field, "") != value:
                        conflicts.pop(f"{item}.{field}", None)
                    it["fields"][field] = value
            elif kind == "add":
                section = str(op.get("section") or "")
                if section not in site.sections or section == "skills":
                    raise ValueError(f"{site.name} has no {section}")
                fields = {k: str(v) for k, v in (op.get("fields") or {}).items() if k in site.fields(section)}
                iid = sync.new_id(base, local)
                at = max((n + 1 for n, i in enumerate(local["items"]) if i["section"] == section), default=len(local["items"]))
                local["items"].insert(at, {"id": iid, "section": section, "fields": fields})
                item = iid
            elif kind == "remove":
                if find() is None:
                    raise KeyError(item)
                local["items"] = [i for i in local["items"] if i["id"] != item]
                conflicts = {k: v for k, v in conflicts.items() if not k.startswith(item + ".")}
            elif kind == "revert" and str(op.get("change") or "").startswith(("form.", "attachment")):
                raise ValueError("what the personal part and the attached file should say comes from the applicant details "
                                 "and the resume: untick it, or change it there")
            elif kind == "revert":
                local = sync.revert(base or sync.empty(), local, str(op.get("change") or ""))
                pre = str(op.get("change") or "").removeprefix("item.")
                conflicts = {k: v for k, v in conflicts.items() if not (k.startswith(pre + ".") or k == pre)}
            elif kind == "settle":
                key, take = str(op.get("key") or ""), op.get("take")
                c = conflicts.pop(key, None)
                if c is None:
                    raise KeyError(key)
                if take == "site":
                    _set_value(local, key, c["site"])
            elif kind == "add_skills":
                have = {s.lower() for s in local["skills"]}
                local["skills"] += [s for s in op.get("skills") or [] if isinstance(s, str) and s.lower() not in have]
            else:
                raise ValueError(f"unknown op {kind!r}")
            self.save(site.id, local=local, conflicts=conflicts)
            return {"item": item}

    # ---- pushing to the site (Claude, in the browser) ------------------------------------
    def report(self, site: Site, change_id: str, state: str, note: str = "", **extra: Any) -> dict:
        if state not in APPLY_STATES:
            raise ValueError(f"state must be one of {', '.join(APPLY_STATES)}")
        with self.lock:
            st = self.load(site.id)
            base, local = self.copies(site.id, st)
            pend = {p["id"]: p for p in self.pending(site, st)}
            applied = dict(st.get("applied") or {})
            if change_id not in pend and not (state == "done" and change_id in (st.get("applying") or [])):
                raise KeyError(change_id)
            applied[change_id] = {"state": state, "note": note, "at": time.time(), **extra}
            fields: dict[str, Any] = {"applied": applied}
            change = pend.get(change_id)
            if state == "done" and change is not None:
                b = sync.clean(base or sync.empty())
                if change["section"] == "form":
                    want, _ = self.form_answer(site, change["item"], st)
                    b.setdefault("form", {})[change["item"]] = want
                    fields["form_pushed"] = {**(st.get("form_pushed") or {}), change["item"]: {"want": want, "site": None}}
                elif change["section"] == "attachment":
                    want = self.attachment_want(site, st)
                    b["attachment"] = want["name"]
                    fields["attachment_sent"] = {**want, "at": time.time()}
                else:
                    b = sync.pushed(b, local or sync.empty(), change)
                fields["base"] = b
            return self.save(site.id, **fields)

    def choose(self, site: Site, *, subset_id: str | None = None, lang: str | None = None,
               ticks: dict | None = None) -> dict:
        fields: dict[str, Any] = {}
        if subset_id is not None:
            fields["subset_id"] = subset_id
        if lang is not None:
            fields["lang"] = lang
        if ticks is not None:
            fields["ticks"] = {str(k): bool(v) for k, v in ticks.items()}
        return self.save(site.id, **fields)


def _same_home(a: str, b: str) -> bool:
    plain = lambda u: re.sub(r"^https?://(www\.)?", "", u.strip(), flags=re.I).rstrip("/")   # noqa: E731
    (ah, _, ap), (bh, _, bp) = plain(a).partition("/"), plain(b).partition("/")
    return ah.lower() == bh.lower() and ap == bp


def _dates(fields: dict) -> dict:
    """Dates the way the copy keeps them: YYYY-MM (or YYYY, or "present"), whatever the site wrote."""
    out = dict(fields)
    for k in ("start", "end", "date"):
        if out.get(k):
            d = profile.norm_date(str(out[k]))
            if re.fullmatch(r"\d{4}(-\d{2})?|present", d):
                out[k] = d
    return out


def _value(p: dict, key: str) -> str:
    """A conflict's field in a profile: "basics.<name>" or "<item id>.<field>"."""
    a, _, f = key.partition(".")
    if a == "basics":
        return str((p.get("basics") or {}).get(f) or "")
    it = next((i for i in p.get("items") or [] if i["id"] == a), None)
    return str((it or {}).get("fields", {}).get(f) or "")


def _set_value(p: dict, key: str, value: str) -> None:
    a, _, f = key.partition(".")
    if a == "basics":
        p["basics"][f] = value
        return
    it = next((i for i in p["items"] if i["id"] == a), None)
    if it is not None:
        it["fields"][f] = value
