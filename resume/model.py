"""resume.yaml data model.

See SKILL.md for the documented schema. Principles:
  - `entries` is the experience library: append-only in spirit, never limited to one page.
  - Every entry has a fact layer (`notes`, `evidence`) that no template ever renders, and may have
    `interview`, its mock interview (questions, answers, follow-ups), private in the same way.
  - A `subset` is the resume for one kind of role: it references entry ids plus its own
    headline, template and layout; it never copies content. The reserved subset `ALL` is the
    full set: every entry and every contact, in library order (its `entries` are ignored).
    Files before schema 2 called subsets `versions`; `migrate` renames the key.
  - Any text field may be a plain string or a per-language map like {en: ..., zh: ...}.
"""
from __future__ import annotations

import re
from typing import Any

from core.i18n import t
from core.store import fingerprint, to_plain

from . import langs as L

SCHEMA_VERSION = 3


def check(doc: Any) -> None:
    """ValueError when a parsed file is no resume of this app: another program's YAML, a list, a plain text, or a part
    of the wrong kind. The window can draw none of them (it stayed blank, 2026-12-24)."""
    if not isinstance(doc, dict) or not any(k in doc for k in ("profile", "entries", "subsets", "versions", "sections")):
        raise ValueError(t("it has no profile, entries or subsets"))
    for key, kind in (("profile", dict), ("settings", dict), ("sections", list), ("entries", list), ("subsets", list), ("versions", list)):
        v = doc.get(key)
        if v is not None and not (isinstance(v, kind) and (kind is dict or all(isinstance(x, dict) for x in v))):
            raise ValueError(t("“{key}” is not in the form a resume uses", key=key))


def migrate(doc: Any) -> bool:
    """Bring an older file up to date in place (keys keep their place and comments). True when what the file says
    changed; a new schema number alone is set in memory and goes to disk with the next save, so opening a file
    never rewrites it for that (and every read upgrades it the same way until then).
    Schema 2: `versions` became `subsets`. Schema 3: a list section (专业技能) shows, in a subset, only the skills
    its chosen entries back (resume/skills.py); every subset of an older file keeps showing what it showed."""
    if not isinstance(doc, dict):
        return False
    changed = _rename_versions(doc)
    from . import skills
    changed = skills.old_levels(doc) or changed
    if int(doc.get("schema_version") or 0) < 3:
        changed = _skills_v3(doc) or changed
        if "schema_version" in doc:
            doc["schema_version"] = SCHEMA_VERSION
        elif hasattr(doc, "insert"):
            doc.insert(0, "schema_version", SCHEMA_VERSION)
        else:
            doc["schema_version"] = SCHEMA_VERSION
    return changed


def _skills_v3(doc: Any) -> bool:
    from . import skills
    changed = False
    for e in doc.get("entries") or []:
        fixed = skills.rejoin(list(e.get("tech") or []))
        if fixed is not None:
            e["tech"] = fixed
            changed = True
    by_id = {str(e.get("id")): e for e in doc.get("entries") or []}
    for v in doc.get("subsets") or []:
        if is_all(v):
            continue
        chosen = [by_id[str(i)] for i in v.get("entries") or [] if str(i) in by_id]
        for e in chosen:
            if skills.is_list(doc, e):
                changed = skills.pin(doc, v, e, list(e.get("tech") or []), chosen) or changed
    return changed


def _rename_versions(doc: Any) -> bool:
    if "versions" not in doc:
        return False
    old = doc["versions"]
    if doc.get("subsets"):  # both (an older tool wrote the old key again): keep every subset once
        have = {str(v.get("id")) for v in doc["subsets"]}
        doc["subsets"].extend(v for v in old or [] if str(v.get("id")) not in have)
        del doc["versions"]
    elif hasattr(doc, "insert"):  # ruamel map: the new key takes the old one's place
        pos = list(doc.keys()).index("versions")
        comment = doc.ca.items.pop("versions", None)   # a comment line above the key is kept under its name
        doc.pop("subsets", None)
        del doc["versions"]
        doc.insert(pos, "subsets", old)
        if comment:
            doc.ca.items["subsets"] = comment
    else:
        doc.pop("subsets", None)
        doc["subsets"] = doc.pop("versions")
    if "schema_version" in doc and (doc.get("schema_version") or 0) < 2:
        doc["schema_version"] = 2
    return True

DEFAULT_SECTIONS = [
    {"id": "education", "kind": "timeline"},
    {"id": "experience", "kind": "timeline"},
    {"id": "projects", "kind": "timeline"},
    {"id": "skills", "kind": "list"},
    {"id": "awards", "kind": "timeline"},
]


def section_title(section_id: str, lang: str) -> str | None:
    """A default section's title in one resume language (None for custom sections)."""
    titles = L.SECTION_TITLES.get(lang) or L.SECTION_TITLES["en"]
    return titles.get(section_id)


# The sections whose bullets and subtitle-and-tech line are held to the length range (2026-12-17: only
# internships, work and projects): education, awards and the like are short by nature. A section's own `fit: true/false`
# (switched on the section's row in the window) wins over this default.
FIT_SECTIONS = ("experience", "internship", "internships", "work", "projects")


def section_fits(s: dict) -> bool:
    v = s.get("fit")
    return bool(v) if v is not None else str(s.get("id")) in FIT_SECTIONS


def default_sections(languages: list[str]) -> list[dict]:
    out = []
    for s in DEFAULT_SECTIONS:
        names = {lang: section_title(s["id"], lang) for lang in languages}
        out.append({"id": s["id"], "title": names[languages[0]] if len(languages) == 1 else names, "kind": s["kind"]})
    return out


def add_language_titles(doc: Any, lang: str) -> None:
    """A language was added: give the default sections their titles in it (custom ones are left to the user)."""
    for s in doc.get("sections") or []:
        name = section_title(str(s.get("id")), lang)
        title = s.get("title")
        if not name or (isinstance(title, dict) and title.get(lang)):
            continue
        if isinstance(title, dict):
            title[lang] = name
        elif title:  # one shared string so far: keep it for the languages that had it
            others = [x for x in (doc.get("settings") or {}).get("languages") or [] if x != lang]
            s["title"] = {**{o: title for o in others}, lang: name}


ALL_ID = "ALL"
# How long a bullet may be, as a share of one line: never shorter than the least, never longer than the most;
# anything between is fine. Each subset sets its own under Layout (`bullet_min` / `bullet_max`, in %): 70-100
# means one full-ish line, 70-150 lets a bullet run onto a second line (2026-11-15).
LINE_MIN = 0.70
LINE_MAX = 1.00


def bullet_range(layout: dict | None) -> tuple[float, float]:
    """(least, most) share of a line a bullet may fill, from a subset's layout."""
    def pct(key: str, default: float) -> float:
        try:
            return float((layout or {}).get(key))
        except (TypeError, ValueError):
            return default
    lo = min(max(pct("bullet_min", LINE_MIN * 100), 0), 100) / 100
    hi = min(max(pct("bullet_max", LINE_MAX * 100), lo * 100, 50), 300) / 100
    return lo, hi


def off_range(m: dict, lo: float, hi: float) -> str | None:
    """'long' or 'short' when a measured bullet ({n: lines, fill: width / one line}) is out of range, else None.
    Up to one line (most <= 100%), a bullet that wraps is long whatever its width says (a word that didn't fit)."""
    if m["fill"] > hi + 1e-9 or (hi <= 1 and m["n"] > 1):
        return "long"
    if m["fill"] < lo - 1e-9:
        return "short"
    return None


def default_all_subset(lang: str = "en") -> dict:
    return {"id": ALL_ID, "label": "All entries", "lang": lang, "template": "classic", "headline": "", "layout": {}}


def is_all(subset: Any) -> bool:
    return bool(subset) and str(subset.get("id")) == ALL_ID


DEFAULT_LAYOUT = {
    "paper": "a4",          # a4 | letter
    "font_size": 10.0,      # pt, any value
    "line_spread": 1.0,
    "margin_x": 1.4,        # cm
    "margin_y": 1.2,        # cm
    "section_sep": 6.0,     # pt before each section title
    "entry_sep": 3.0,       # pt between entries
    "item_sep": 1.0,        # pt between bullets
    "accent": "1F4E79",     # hex, no '#'
    "font": "",             # Latin font name; empty = default (see render/fonts.py)
    "cjk_font": "",         # Chinese font name; empty = default (FandolSong)
    "bullet_min": 70,       # % of a line a bullet fills at least (bullet_range)
    "bullet_max": 100,      # % of a line a bullet fills at most; over 100 lets it wrap
}


def skeleton(lang: str = "en") -> dict:
    """A new, empty file whose resume language is `lang` (the computer's language by default)."""
    all_v = default_all_subset(lang)
    return {
        "schema_version": SCHEMA_VERSION,
        "settings": {"languages": [lang], "export_dir": "exports"},
        "profile": {"name": "Your Name", "contacts": [], "notes": ""},
        "sections": default_sections([lang]),
        "entries": [],
        "subsets": [all_v],
    }


# ---- text helpers --------------------------------------------------------
# Font Awesome 5 icon for a contact, chosen from its label first, then from its link.
CONTACT_ICONS = [
    (("email", "mail"), ("mailto:",), "envelope"),
    (("phone", "mobile", "tel"), ("tel:",), "mobile-alt"),
    (("linkedin",), ("linkedin.com",), "linkedin"),
    (("github",), ("github.com",), "github"),
    (("wechat", "weixin"), (), "weixin"),
    (("location", "address", "city"), (), "map-marker-alt"),
    (("website", "site", "homepage", "portfolio", "blog"), ("http",), "globe"),
]


def contact_icon(label: str, url: str) -> str:
    """Icon name for a contact, or '' when nothing fits."""
    label, url = label.lower(), url.lower()
    for words, _, icon in CONTACT_ICONS:
        if any(w in label for w in words):
            return icon
    for _, prefixes, icon in CONTACT_ICONS:
        if any(p in url for p in prefixes):
            return icon
    return ""


def tr(value: Any, lang: str) -> str:
    """Resolve a plain-or-per-language text value for one language."""
    if value is None:
        return ""
    if isinstance(value, dict):
        v = value.get(lang)
        if v:
            return str(v)
        for other in value.values():  # fall back to any language that has text
            if other:
                return str(other)
        return ""
    return str(value)


def bullet_text(value: Any, lang: str) -> str:
    """One bullet in one language. Unlike tr(), an explicit empty value hides the bullet in that
    language ({en: '...', zh: ''} = not on the Chinese resume), so each language can keep its own
    number of bullets. Only a missing key falls back to another language."""
    if isinstance(value, dict) and lang in value:
        return str(value.get(lang) or "")
    return tr(value, lang)


_CJK_RE = re.compile(r"[぀-ヿ㐀-鿿가-힯]")


def _lacks(value: Any, lang: str, bullet: bool = False) -> bool:
    if isinstance(value, dict):
        others = any(v for k, v in value.items() if k != lang)
        return others and (lang not in value if bullet else not value.get(lang))
    if bullet and value:  # one plain string for every language: flag it where it is the wrong script
        return L.is_cjk(lang) != bool(_CJK_RE.search(str(value)))
    return False


def missing_text(entry: Any, lang: str) -> dict:
    """What this entry still lacks in `lang` (it would fall back to another language)."""
    fields = [k for k in ("title", "subtitle", "location") if _lacks(entry.get(k), lang)]
    bullets = [i for i, b in enumerate(entry.get("bullets") or []) if _lacks(b, lang, bullet=True)]
    return {"fields": fields, "bullets": bullets} if fields or bullets else {}


_PRESENT = {"present", "now", "current", "至今", "今"} | {v["present"].lower() for v in L.LANGS.values()}


def fmt_date(value: Any, lang: str) -> str:
    s = tr(value, lang).strip()
    if not s:
        return ""
    if s.lower() in _PRESENT:
        return L.present(lang)
    m = re.fullmatch(r"(\d{4})-(\d{1,2})(?:-\d{1,2})?", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12:
            return L.format_month(y, mo, lang)
    return s


def is_present(value: Any) -> bool:
    return str(value or "").strip().lower() in _PRESENT


def date_range(entry: dict, lang: str) -> str:
    """"2025.07 – 2027.06（预计）", "2026.09至今", "Sep 2026 – Present"."""
    start, end = fmt_date(entry.get("start"), lang), fmt_date(entry.get("end"), lang)
    now = is_present(entry.get("end"))
    if end and entry.get("expected") and not now:
        end = L.expected(end, lang)
    if start and end:
        return f"{start}{end}" if now and lang in L.PRESENT_JOINS else f"{start} – {end}"
    return start or end


# ---- contacts a subset hides -----------------------------------------------
# `hide_contacts` names a contact by its label, as people and the AI write it. Two contacts with one label (or none)
# can't be told apart by it: those get an `id` of their own, named there instead.
def contact_hidden(c: Any, hidden: Any) -> bool:
    names = {str(x) for x in hidden or []}
    return str(c.get("label") or "") in names or bool(c.get("id")) and str(c.get("id")) in names


def _name_hidden(doc: Any, sub: Any, hide: list[bool], drop: set[str] = frozenset()) -> None:
    """Write `sub`'s hide_contacts so that exactly the contacts marked in `hide` are hidden. Names of no contact stay
    (a contact taken out may come back), except those in `drop`."""
    contacts = (doc.get("profile") or {}).get("contacts") or []
    labels = [str(c.get("label") or "") for c in contacts]
    names: list[str] = []
    for i, c in enumerate(contacts):
        if not hide[i]:
            continue
        if labels[i] and labels.count(labels[i]) == 1:
            names.append(labels[i])
            continue
        if not c.get("id"):
            taken = {str(x.get("id")) for x in contacts}
            c["id"] = next(f"contact-{n}" for n in range(1, len(taken) + 2) if f"contact-{n}" not in taken)
        names.append(str(c["id"]))
    known = set(labels) | {str(c.get("id")) for c in contacts if c.get("id")}
    old = [str(x) for x in sub.get("hide_contacts") or []]
    new = [x for x in old if x in names or x not in known and x not in drop]
    new += [x for x in names if x not in new]
    if new == old:
        return
    if new:
        sub["hide_contacts"] = new
    else:
        sub.pop("hide_contacts", None)


def keep_hidden(doc: Any, before: list[dict], skip: str = "") -> None:
    """The profile's contacts were edited (`before`: what they were): a contact hidden in a subset stays hidden there
    under its new label, and one shown stays shown. An edited contact is known by its id, else its label, else its
    value; the ones left pair up in order, as contacts keep their places in the window."""
    now = (doc.get("profile") or {}).get("contacts") or []
    was: list[int | None] = [None] * len(now)
    left = list(range(len(before)))
    plain = [to_plain(c) for c in now]
    for same in (lambda a, b: a == b, lambda a, b: a.get("id") and a.get("id") == b.get("id"),
                 lambda a, b: a.get("label") and a.get("label") == b.get("label"),
                 lambda a, b: a.get("value") and a.get("value") == b.get("value"), lambda a, b: True):
        for i, c in enumerate(plain):
            if was[i] is None:
                j = next((j for j in left if same(c, before[j])), None)
                if j is not None:
                    was[i] = j
                    left.remove(j)
    gone = {str(c.get("label") or "") for c in before} - {str(before[j].get("label") or "") for j in left}
    for v in doc.get("subsets") or []:
        names = v.get("hide_contacts")
        if names and not is_all(v) and str(v.get("id")) != skip:
            _name_hidden(doc, v, [j is not None and contact_hidden(before[j], names) for j in was], gone)


def set_contact_hidden(doc: Any, subset: Any, index: int, hide: bool) -> None:
    """Hide or show one contact of the profile in one subset. Labels two contacts share become ids first, in every subset."""
    contacts = (doc.get("profile") or {}).get("contacts") or []
    label = str(contacts[index].get("label") or "")
    alone = bool(label) and [str(c.get("label") or "") for c in contacts].count(label) == 1
    for v in doc.get("subsets") or []:
        names = v.get("hide_contacts")
        if v is subset:
            marks = [contact_hidden(c, names) for c in contacts]
            marks[index] = hide
            _name_hidden(doc, v, marks)
        elif names and not alone and not is_all(v):
            _name_hidden(doc, v, [contact_hidden(c, names) for c in contacts])


def rename_section(doc: Any, old: str, new: str) -> None:
    """A section's id changed: its entries, and every subset's order and hidden sections, follow it."""
    for s in doc.get("sections") or []:
        if str(s.get("id")) == old:
            fits = section_fits(s)
            s["id"] = new
            if section_fits(s) != fits:   # the length range went by the old id
                s["fit"] = fits
    for e in doc.get("entries") or []:
        if str(e.get("section")) == old:
            e["section"] = new
    for v in doc.get("subsets") or []:
        for key in ("sections", "hide_sections"):
            ids = v.get(key) or []
            for i, x in enumerate(ids):
                if str(x) == old:
                    ids[i] = new


# ---- lookup --------------------------------------------------------------
KINDS = ("profile", "settings", "sections", "entry", "subset")


def get_item(doc: Any, kind: str, item_id: str | None = None) -> Any:
    if kind in ("profile", "settings", "sections"):
        return doc.get(kind)
    coll = doc.get("entries" if kind == "entry" else "subsets") or []
    for item in coll:
        if str(item.get("id")) == str(item_id):
            return item
    return None


def interview_question(entry: Any, path: list[int]) -> Any:
    """One question of an entry's mock interview: `path` [2, 0] is the first follow-up of the third question."""
    items, q = entry.get("interview") or [], None
    for i in path:
        if not isinstance(i, int) or not 0 <= i < len(items):
            return None
        q = items[i]
        items = q.get("follow_ups") or []
    return q


def interview_path(path: list[int]) -> str:
    """[2, 0] -> interview[2].follow_ups[0], the way Claude finds it in the file."""
    return "interview" + "".join(f"[{i}]" if n == 0 else f".follow_ups[{i}]" for n, i in enumerate(path))


def get_subset(doc: Any, subset_id: str) -> Any:
    """Like get_item, but ALL always exists (a file may not have saved it yet)."""
    v = get_item(doc, "subset", subset_id)
    if v is None and subset_id == ALL_ID:
        return default_all_subset(first_lang(doc))
    return v


def first_lang(doc: Any) -> str:
    """The file's main resume language (the first one in settings)."""
    return str(((doc.get("settings") or {}).get("languages") or ["en"])[0])


def section_order(doc: Any, subset: Any) -> list[str]:
    """Every section id in the order this subset shows them. The order belongs to the subset;
    ids it doesn't list yet (sections added later) go last, in the order of the sections list."""
    ids = [str(s.get("id")) for s in doc.get("sections") or []]
    listed = [str(s) for s in (subset or {}).get("sections") or [] if str(s) in ids]
    return list(dict.fromkeys(listed + ids))


def with_all(subsets: list, lang: str = "en") -> list:
    """Subsets as the UI sees them: ALL first, then the others."""
    rest = [v for v in subsets if not is_all(v)]
    found = next((v for v in subsets if is_all(v)), None)
    return [found if found is not None else default_all_subset(lang), *rest]


def hashes(doc: Any) -> dict:
    return {
        "profile": fingerprint(doc.get("profile")),
        "settings": fingerprint(doc.get("settings")),
        "sections": fingerprint(doc.get("sections")),
        "entry": {str(e.get("id")): fingerprint(e) for e in doc.get("entries") or []},
        "subset": {str(v.get("id")): fingerprint(v) for v in doc.get("subsets") or []},
    }


def next_entry_id(doc: Any) -> str:
    """Internal, stable, section-independent id. The UI never shows it: the sidebar numbers
    entries within their own section instead, so renaming or moving sections changes nothing."""
    nums = [int(m.group(1)) for e in doc.get("entries") or []
            if (m := re.fullmatch(r"EXP-(\d+)", str(e.get("id", "")), re.IGNORECASE))]
    return f"EXP-{(max(nums) + 1) if nums else 1:03d}"


def next_subset_id(doc: Any, taken: Any = ()) -> str:
    """The next SUB-xxx, past every subset's id and any in `taken` (deleted subsets that still have versions)."""
    ids = [str(v.get("id", "")) for v in doc.get("subsets") or []] + [str(x) for x in taken]
    nums = [int(m.group(1)) for i in ids if (m := re.fullmatch(r"(?:SUB|JOB)-(\d+)", i))]   # JOB-: older files
    return f"SUB-{(max(nums) + 1) if nums else 1:03d}"


def validate(doc: Any) -> list[str]:
    """Human-readable warnings; never blocks saving."""
    warn: list[str] = []
    ids = [str(e.get("id")) for e in doc.get("entries") or []]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        warn.append(t("Duplicate entry ID: {id}", id=dup))
    section_ids = {str(s.get("id")) for s in doc.get("sections") or []}
    for e in doc.get("entries") or []:
        if str(e.get("section")) not in section_ids:
            warn.append(t("“{name}” belongs to no section, so it appears on no resume", name=tr(e.get("title"), first_lang(doc)) or t("(untitled)")))
    known = set(ids)
    for v in doc.get("subsets") or []:
        if is_all(v):
            continue
        lost = sum(str(ref) not in known for ref in v.get("entries") or [])
        if lost:
            warn.append(t("“{name}” includes {n} entry that no longer exists", "“{name}” includes {n} entries that no longer exist",
                          name=v.get("label") or v.get("id"), n=lost))
    return warn


# ---- view (engine-agnostic) ---------------------------------------------
def build_view(doc: Any, subset: dict) -> dict:
    """Resolve one subset into plain, single-language data for a renderer.

    Text keeps the tiny inline markup (**bold**, *italic*, [text](url)); each
    renderer converts it to its own syntax. The fact layer is dropped here, so no
    template can leak it.
    """
    lang = str(subset.get("lang") or "en")
    layout = dict(DEFAULT_LAYOUT)
    layout.update(to_plain(subset.get("layout") or {}))
    accent = str(layout.get("accent") or "").lstrip("#").upper()
    layout["accent"] = accent if re.fullmatch(r"[0-9A-F]{6}", accent) else DEFAULT_LAYOUT["accent"]
    if layout.get("paper") not in ("a4", "letter"):
        layout["paper"] = "a4"

    everything = is_all(subset)
    by_id = {str(e.get("id")): e for e in doc.get("entries") or []}
    if everything:
        chosen = list(doc.get("entries") or [])
    else:
        chosen = [by_id[str(i)] for i in subset.get("entries") or [] if str(i) in by_id]

    rank = {sid: i for i, sid in enumerate(section_order(doc, subset))}
    sections = sorted(doc.get("sections") or [], key=lambda s: rank[str(s.get("id"))])
    hidden = {str(s) for s in subset.get("hide_sections") or []}

    p = doc.get("profile") or {}
    hidden_contacts = [] if everything else subset.get("hide_contacts") or []
    headline = subset.get("headline") if "headline" in subset else p.get("headline")  # older files
    profile = {
        "name": tr(p.get("name"), lang),
        "headline": tr(headline, lang),
        "contacts": [{"label": tr(c.get("label"), lang), "value": tr(c.get("value"), lang),
                      "url": tr(c.get("url"), lang),
                      "icon": contact_icon(tr(c.get("label"), lang), tr(c.get("url"), lang))}
                     for c in p.get("contacts") or []
                     if not contact_hidden(c, hidden_contacts)],
    }

    from . import skills
    frozen = subset.get("_shown") or {}   # a kept version: what each list entry showed then
    everywhere = None if everything else skills.backed(doc, list(doc.get("entries") or []))
    out_sections = []
    ref = 0
    for s in sections:
        sid = str(s.get("id"))
        if sid in hidden:
            continue
        items = []
        for e in chosen:
            if str(e.get("section")) != sid:
                continue
            tech = e.get("tech") or []
            if str(s.get("kind") or "") == "list":
                tech = frozen[str(e.get("id"))] if str(e.get("id")) in frozen else skills.visible(doc, subset, e, chosen, everywhere)
                if not tech and e.get("tech") and not any(bullet_text(b, lang).strip() for b in e.get("bullets") or []):
                    continue   # every skill of the line is hidden here: the line goes
            kept = [(i, bullet_text(b, lang)) for i, b in enumerate(e.get("bullets") or [])]
            kept = [(i, t) for i, t in kept if t.strip()]
            items.append({
                "id": str(e.get("id")),
                "ref": ref,                       # renderers report per-bullet line counts as ref.index
                "title": tr(e.get("title"), lang),
                "subtitle": tr(e.get("subtitle"), lang),
                "location": tr(e.get("location"), lang),
                "dates": date_range(e, lang),
                "link": tr(e.get("link"), lang),
                "tech": [tr(t, lang) for t in tech if tr(t, lang)],
                "bullets": [t for _, t in kept],
                "bidx": [i for i, _ in kept],     # each shown bullet's index in the entry's list
            })
            ref += 1
        if items:
            out_sections.append({"id": sid, "title": tr(s.get("title"), lang),
                                 "kind": str(s.get("kind") or "timeline"), "fit": section_fits(s), "entries": items})

    missing = []
    for e in chosen:
        if str(e.get("section")) in hidden or not any(str(s.get("id")) == str(e.get("section")) for s in sections):
            continue
        gap = missing_text(e, lang)
        if gap:
            missing.append({"id": str(e.get("id")), **gap})

    return {"lang": lang, "profile": profile, "sections": out_sections, "layout": layout,
            "template": str(subset.get("template") or "classic"), "missing": missing}
