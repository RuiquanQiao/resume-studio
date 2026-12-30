"""The employer directory (公司库): every employer of the open campus-employers database, shipped with the app and
kept up to date while it runs (2026-11-20).

The database is its own public repository (github.com/RuiquanQiao/campus-employers). Its compact per-country files,
`docs/data/<cc>.json` ({"fields": [...], "rows": [[...], ...]}) and `docs/data/index.json` ({"updated", "countries":
[{code, employers, careers, system, sha}], version}), are copied into jobhunt/data/directory/ by scripts/sync_directory.py,
so a fresh install has every employer offline. Once a day at most, in the background, the app reads index.json on
GitHub; when it is newer, the country files that changed go into the data folder's cache (<data>/.cache/directory/).
The newer of the two copies is the one read, one country at a time.

The directory is read-only and kept apart from the user's own company list: thousands of employers on that list
would bury the few the user applies to. A row is added to the list by the user (the window's 添加, `hunt.py
directory --add`), mapped by `to_company` into the fields Hunt.add_company takes.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import natures, quotes, strength
from core.atomic import replace as atomic_replace

BUNDLED = Path(__file__).resolve().parent / "data" / "directory"
REMOTE = "https://raw.githubusercontent.com/RuiquanQiao/campus-employers/main/docs/data/"
LOGO_FILE = re.compile(r"[0-9a-f]{12}\.webp")   # named by its own content: a changed logo is another file
FIELDS = ["name", "full_name", "aliases", "nature", "industry", "sub", "parent", "hq", "cities", "listed", "scale",
          "website", "campus_site", "system", "hires", "roles", "notes", "logo", "industries", "business", "intro", "facts"]
CHECK_EVERY = 24 * 3600   # seconds between two looks at GitHub
PAGE = 50                 # rows per page in the window
MOST = 5000               # rows at most in one answer: the window asks again for as many as it shows


def valid_index(v: Any) -> bool:
    return (isinstance(v, dict) and isinstance(v.get("updated"), str) and isinstance(v.get("countries"), list)
            and all(isinstance(c, dict) and isinstance(c.get("code"), str) and c["code"].isalpha() and len(c["code"]) == 2
                    for c in v["countries"]))


def valid_country(v: Any) -> bool:
    return (isinstance(v, dict) and isinstance(v.get("fields"), list) and "name" in v["fields"]
            and isinstance(v.get("rows"), list) and all(isinstance(r, list) for r in v["rows"]))


def version(idx: dict | None) -> str:
    """Which copy is newer: the index's build time ("version", UTC, 2026-11-20T10:31:00Z) when it has one, else its
    day ("updated"). Two copies built the same day differ only by their version (2026-11-20: a copy synced while
    the Australian list was still being written said 2026-11-20 like the finished one, and was never replaced).
    A day alone sorts before any build time of that day, after every one of the day before."""
    return str((idx or {}).get("version") or (idx or {}).get("updated") or "")


def sha_of(entry: dict) -> str:
    """A country file's hash as its index gives it: "sha" (the first 12 hex of its sha256) or a whole "sha256"."""
    return str(entry.get("sha") or entry.get("sha256") or "").lower()


def matches_sha(data: bytes, sha: str) -> bool:
    return not sha or hashlib.sha256(data).hexdigest().startswith(sha)


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _fetch(url: str) -> bytes:
    """GitHub raw, with the patience a far site gets (raw.githubusercontent.com is slow or cut off in mainland China)."""
    from . import patience

    def call(timeout: float) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": "ResumeStudio-directory"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    return patience.ask(url, call, patience.of(url, 30, 2, (5,)), net=(urllib.error.URLError, TimeoutError, OSError),
                        answered=(urllib.error.HTTPError,), answered_is_final=True)


# ---- one employer, as the user's company list keeps one -------------------------------------------------------

def nature_of(code: str, parent: str = "") -> str:
    """The database's nature as the app's own (jobhunt/natures.py). China's codes are the app's; another country's
    `<cc>.company` is a private company when it has no parent (a subsidiary may be a foreign group's arm, which is
    left for the AI to fill rather than guessed), `<cc>.state` a state-owned enterprise, `<cc>.government`
    government, `<cc>.research` and `<cc>.university` university / research, `<cc>.nonprofit` non-profit."""
    code = str(code or "").strip().lower()
    if code in natures.IDS:
        return code
    cc, _, kind = code.partition(".")
    if f"{cc}.{kind}" in natures.SUBTYPE:
        return f"{cc}.{kind}"
    return {"company": "" if str(parent or "").strip() else "private", "state": "soe", "government": "government",
            "research": "academic", "university": "academic", "nonprofit": "nonprofit"}.get(kind, "")


def figures_page(code: str) -> str:
    """The page a listed employer's figures were read from, for a code as the database writes it (300750.SZ, 00700.HK, AAPL.US)."""
    c, _, market = str(code or "").partition(".")
    base = "https://emweb.securities.eastmoney.com/"
    if market in ("SH", "SZ", "BJ") and c.isdigit():
        return f"{base}pc_hsf10/pages/index.html?type=web&code={market}{c}"
    if market == "HK" and c.isdigit():
        return f"{base}PC_HKF10/pages/home/index.html?type=web&code={c}"
    return f"{base}pc_usf10/pages/index.html?type=web&code={c}" if c else ""


def facts_of(rec: dict) -> dict:
    """The database's figures as the app keeps a company's strength (jobhunt/strength.py)."""
    f = rec.get("facts") if isinstance(rec.get("facts"), dict) else {}
    item = str(f.get("item") or "")   # not a listed company: the figures come from its Wikidata item
    src = f"https://www.wikidata.org/wiki/{item}" if re.fullmatch(r"Q\d+", item) else figures_page(f.get("code") or "")
    out: dict = {k: f[k] for k in ("founded", "growth", "standing", "group") if f.get(k)}
    if rec.get("listed"):
        out.update(listed="yes", ticker=str(rec["listed"]))
    own = f.get("src") if isinstance(f.get("src"), dict) else {}   # a figure from a published list has its own period and page

    def read_at(k: str) -> dict:
        period, url = (own.get(k) or [f.get("period") or "", src])[:2]
        return {"value": f[k], "as_of": period, "source": url}
    if f.get("employees"):
        out["employees"] = read_at("employees")
    for k in ("revenue", "profit", "assets"):
        if f.get(k) is not None and f.get("currency"):
            out[k] = {**read_at(k), "currency": f["currency"]}
    if f.get("valuation") and f.get("valuation_currency"):
        out["valuation"] = {**read_at("valuation"), "currency": f["valuation_currency"]}
    if f.get("funding"):
        out["funding"] = f["funding"]
    if f.get("cap") and f.get("cap_currency"):
        out["cap"] = {"value": f["cap"], "currency": f["cap_currency"], "as_of": f.get("cap_date") or "",
                      "source": quotes.page(quoted[0]) if (quoted := quotes.codes(rec.get("listed") or "")) else src}
    try:
        return strength.merge({}, strength.clean_facts(out))
    except ValueError:   # a newer database's point this version doesn't know: the row still shows
        return {}


def industries_of(rec: dict) -> list[str]:
    return [i for i in rec.get("industries") or [] if i in strength.industries()]


def to_company(rec: dict) -> dict:
    """The fields Hunt.add_company takes for a directory record: its name and other names (the registered name
    among them, so the list knows it by that too), industries and business, strength, introduction, nature, headquarters and the cities it hires in, its
    careers site with the system behind it, its homepage, and its notes (who may apply: citizenship, work rights)."""
    name = str(rec.get("name") or "").strip()
    aliases = [str(x).strip() for x in [rec.get("full_name"), *(rec.get("aliases") or [])] if str(x or "").strip()]
    aliases = [a for a in dict.fromkeys(aliases) if a.casefold() != name.casefold()][:12]
    out: dict = {"name": name, "aliases": aliases}
    if industries_of(rec):
        out["industries"] = industries_of(rec)
    if rec.get("business") or rec.get("sub"):
        out["industry"] = str(rec.get("business") or rec["sub"])
    if facts_of(rec):
        out["facts"] = facts_of(rec)
    if rec.get("intro"):
        out["about"] = {"summary": str(rec["intro"]), "sources": [str(rec["website"])] if rec.get("website") else []}
    nat = nature_of(rec.get("nature") or "", rec.get("parent") or "")
    if nat:
        out["nature"] = nat
    if rec.get("hq"):
        out["hq"] = str(rec["hq"])
    cities = [str(x) for x in rec.get("cities") or [] if str(x or "").strip()]
    if cities:
        out["places"] = cities
    if rec.get("campus_site"):
        out["sites"] = [{"url": str(rec["campus_site"]), "kind": "campus", "system": str(rec.get("system") or "")}]
    if rec.get("website"):
        out["homepage"] = str(rec["website"])
    if rec.get("notes"):
        out["note"] = str(rec["notes"])
    return out


def add(hunt: Any, rec: dict, *, different: bool = False) -> dict:
    """Adds a directory record to the user's list. A headquarters or city the place list can't read is left out
    (the company still goes in); a name on the list already raises SameCompany, as any new company does."""
    fields = to_company(rec)
    if different:
        fields["different"] = True
    from .store import _place
    for k in ("hq", "places"):
        vals = [fields[k]] if k == "hq" and k in fields else fields.get(k) or []
        ok = []
        for v in vals:
            try:
                _place(v)
                ok.append(v)
            except ValueError:
                continue
        if k == "hq":
            if ok:
                fields["hq"] = ok[0]
            else:
                fields.pop("hq", None)
        elif ok:
            fields["places"] = ok
        else:
            fields.pop("places", None)
    # a company that only goes by this name too (their Metro Finance as Metro) is asked about, not taken for this one
    fields["namesake"] = Matcher(hunt.companies()).find(rec) is None
    return hunt.add_company(fields)


def same(hunt: Any, rec: dict, cid: str) -> dict:
    """The user says a directory row is a company already on the list (澄岚网络 is their 澄岚游戏): the company gets
    the row's names it lacks as other names, the row's own name first, so the row shows as on the list from now
    on. Nothing else of the company changes. A company with no room left for another name (12) says so."""
    c = hunt.company(cid)
    have = [c["name"], *(c.get("aliases") or [])]
    keys = {_key(n) for n in have}
    new = [n for n in dict.fromkeys(row_names(rec)) if _key(n) not in keys]
    if not new:
        return c
    old = list(c.get("aliases") or [])
    room = 12 - len(old)
    if room <= 0:
        from core.i18n import t
        raise ValueError(t("{company} already has 12 other names: remove one first", company=c["name"]))
    return hunt.update_company(cid, {"aliases": old + new[:room]})


def _key(s: str) -> str:
    from .store import _key as k
    return k(s)


# ---- which company on the user's list a directory row is ------------------------------------------------------
# Users add companies before they find the directory, by the names they know, so a row is on the list when one of
# its names (its name, registered name, other names) is one of a company's (2026-12-16): as written, any case and
# spacing, or as a registered name once the place in front and the legal form behind are left out (深圳市云栈计算机
# 系统有限公司 = 云栈计算机系统有限公司; Arbor Analytics Co., Ltd. = Arbor Analytics Limited), the way a
# registered name is built: place + trade name + line of business + legal form.
# Nothing looser marks a row as on the list. Tried on a real list of a few hundred companies: close names
# (store._close) marked about as many rows as the list has companies, nearly all another employer (a group and
# its arms, 华拓技术 / 华拓精密); a shared official or careers site marked a dozen, all but one another arm of the
# same group (one careers site for the whole group) or a job board the company's page is on. A close name is
# asked about when the row is added (store.look_alike), and 是同一家 there gives the company the row's names.

_FORMS = [  # legal forms, longest first; matched at the end of a name, after its key is made (no spaces or brackets)
    "股份有限公司", "有限责任公司", "有限公司", "株式会社", "公司",
    "companylimited", "corporation", "incorporated", "coltd", "co.,ltd.", "co.,ltd", "co.ltd.", "co.ltd", "ptyltd",
    "pty.ltd.", "limited", "ltd.", "ltd", "inc.", "inc", "corp.", "corp", "llc", "plc", "gmbh", "k.k.", "s.a.", "ag", "co.",
]
_FORM_ENDS = tuple(f.replace(",", "") for f in _FORMS)
_places: frozenset[str] | None = None


def _place_names() -> frozenset[str]:
    """Mainland China's provinces and cities in Chinese (the place a registered name starts with), from the app's own lists,
    each also without its 省 / 市 / 自治区. Read once, when a registered name is first matched."""
    global _places
    if _places is None:
        import gzip
        names: set[str] = set()
        here = Path(__file__).resolve().parent / "data"
        for file, cc_col, names_col in (("admin1.tsv.gz", None, None), ("cities.tsv.gz", 4, 6)):
            try:
                with gzip.open(here / file, "rt", encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("#"):
                            continue
                        cols = line.rstrip("\n").split("\t")
                        if cc_col is None:   # admin1: the code (CN.xx) first, then the names
                            if not cols[0].startswith("CN."):
                                continue
                            langs = next((c for c in cols[1:] if "|" in c), "")
                        else:
                            if len(cols) <= names_col or cols[cc_col] != "CN":
                                continue
                            langs = cols[names_col]
                        zh = (langs.split("|") + ["", ""])[1].strip()
                        if 2 <= len(zh) <= 8 and re.fullmatch(r"[一-鿿]+", zh):
                            names.add(zh)
            except OSError:
                continue
        out = set(names)
        for n in names:   # 深圳 for 深圳市, 广东 for 广东省, 内蒙古 for 内蒙古自治区
            for suf in ("特别行政区", "维吾尔自治区", "壮族自治区", "回族自治区", "自治区", "省", "市"):
                if n.endswith(suf) and len(n) - len(suf) >= 2:
                    out.add(n[:-len(suf)])
        for n in list(out):   # and 深圳市, 广东省 for the lists that give 深圳, 广东
            if not n.endswith(("市", "省", "区")):
                out |= {n + "市", n + "省"}
        _places = frozenset(out)
    return _places


def _has_form(key: str) -> bool:
    return key.replace(",", "").replace("，", "").endswith(_FORM_ENDS)


def core_name(name: str) -> str:
    """A registered name without the place in front (上海, 深圳市, a bracketed (深圳)) and the legal form behind
    (有限公司, Co., Ltd., Pty Ltd), as a key. "" for a name with no legal form (北京大学 is not 北京 + 大学) or
    when what is left is less than a trade name (two characters, three letters)."""
    if not _has_form(_key(str(name or ""))):
        return ""   # most names have no legal form: no more work (29,000 rows are matched on each search)
    k = str(name or "").casefold()
    k = re.sub(r"[（(]\s*([一-鿿]{2,8})\s*[)）]", lambda m: "" if m.group(1) in _place_names() else m.group(0), k)
    k = _key(k).replace(",", "").replace("，", "")
    form = next((f for f in _FORM_ENDS if k.endswith(f) and len(k) > len(f)), "")
    if not form:
        return ""
    k = k[: -len(form)].rstrip(".&")
    # the places in front, province then city (福建宁德…), each only when a trade name and a line of business are left
    # (four characters): 北京银行 and 南京银行 stay two names, never 银行. A trade name that starts with a city
    # (宁德时代) loses it on both sides alike, so the two still meet.
    places = _place_names()
    cut = True
    while cut:
        cut = False
        for n in range(min(len(k) - 4, 8), 1, -1):   # the longest place first
            if k[:n] in places:
                k, cut = k[n:], True
                break
    return k if len(k) >= (2 if re.search(r"[^\x00-\x7f]", k) else 3) else ""


def row_names(r: dict) -> list[str]:
    return [n for n in [r.get("name") or "", r.get("full_name") or "", *(r.get("aliases") or [])] if _key(n)]


# A name can belong to more than one employer: PWC is also Power and Water Corporation, NIO the Northern Ireland Office,
# 北大 Hokkaido University, Metro five employers (2026-12-29, on a real list: 22 rows of 299). One shared name is enough
# only when nothing speaks against it on either side (_borne_out); two different ones always are.

_COUNTRY_WORDS = ("us", "usa", "u.s.", "uk", "u.k.", "gb", "nz", "hk", "sg", "anz", "international", "global",
                  "deutschland", "italia", "nederland", "中国区", "大中华区", "greaterchina", "mainlandchina", "总部")
_REGISTERED = ("s.r.l.", "srl", "s.p.a.", "spa", "b.v.", "bv", "n.v.", "nv", "llp", "sas", "se", "kg", "pteltd", "pte.ltd.", "集团")
_countries: frozenset[str] | None = None


def _country_names() -> frozenset[str]:
    """Every country and region in the interface's languages, as keys: the arm of a group is named after its own."""
    global _countries
    if _countries is None:
        names = json.loads((Path(__file__).resolve().parent / "data" / "territories.json").read_text(encoding="utf-8"))
        _countries = frozenset({_key(n) for langs in names.values() for n in langs.values() if n} | set(_COUNTRY_WORDS))
    return _countries


def _starts(long: str, short: str) -> bool:
    """`long` begins with the whole of `short` (JD Sports with JD, 华为日本 with 华为; Metrofin not with Metro)."""
    a, b = (" ".join(str(x).casefold().split()) for x in (long, short))
    return bool(b) and a.startswith(b) and (len(a) == len(b) or not b[-1].isascii() or not (a[len(b)].isascii() and a[len(b)].isalnum()))


def _is_arm(name: str, n: str) -> bool:
    """`name` is `n` and nothing but a place or a legal form more: PwC Italy, NIO Inc.; not JD Sports."""
    if not _starts(name, n):
        return False
    rest = _key(name)[len(_key(n)):].strip(",.&，")
    while form := next((f for f in (*_FORM_ENDS, *_REGISTERED) if rest.endswith(f)), ""):
        rest = rest[: -len(form)].strip(",.&，")
    return not rest or rest in _country_names()


def _borne_out(c: dict, row: dict, n: str) -> bool:
    """Whether company and row, sharing only the name `n` (a key), are one employer: `n` must be what each is called,
    not merely a short form both happen to go by."""
    mine = [x for x in [c.get("name") or "", *(c.get("aliases") or [])] if _key(x)]
    theirs = row_names(row)
    said = next((x for x in [*theirs, *mine] if _key(x) == n), n)
    others = [x for x in theirs if _key(x) != n]
    if not others:
        return True   # the row has no other name: nothing says it is someone else
    if len({_key(x) for x in mine}) == 1 and (not n.isascii() or len(n) > 4):
        return True   # added by the one name the user knows (CommBank, for Commonwealth Bank); an acronym says too little
    # the company's own name is longer, and by more than a place: Metro, for Metro Finance, is as well the supermarkets'
    own = re.sub(r"\s*[（(][^（）()]*[)）]\s*$", "", c.get("name") or "")
    if _key(own) != n and _starts(own, said) and not _is_arm(own, said) and own.isascii():
        return False
    if n in (_key(row.get("name") or ""), _key(row.get("full_name") or "")):
        return True
    if any(_is_arm(x, said) or (not said.isascii() and _starts(x, said)) for x in others):
        return True
    # another name of the row's agrees with another of the company's: Xiaomi Italy (小米) and Xiaomi
    far = lambda xs: [x for x in xs if len(_key(x)) >= (3 if x.isascii() else 2) and not _starts(x, said) and not _starts(said, x)]  # noqa: E731
    return any(_starts(a, b) or _starts(b, a) for a in far(others) for b in far(mine))


class Matcher:
    """The user's companies, ready to tell which of them a directory row is: `find(row)` → the company or None."""

    def __init__(self, companies: list[dict]):
        self.by_name: dict[str, list[dict]] = {}
        self.by_core: dict[str, list[dict]] = {}
        self._seen: dict[str, dict | None] = {}   # directory row id -> what find said: a list matches 40,000 rows a search
        for c in companies:
            for n in [c.get("name") or "", *(c.get("aliases") or [])]:
                for index, k in ((self.by_name, _key(n)), (self.by_core, core_name(n))):
                    if k and not any(x is c for x in index.get(k, [])):
                        index.setdefault(k, []).append(c)

    def find(self, r: dict) -> dict | None:
        rid = r.get("id") if "_keys" in r else None   # a row of the directory in hand (one matcher, one copy of it)
        if rid is None:
            return self._find(r)
        if rid not in self._seen:
            self._seen[rid] = self._find(r)
        return self._seen[rid]

    def _find(self, r: dict) -> dict | None:
        keys = r.get("_keys")
        if keys is None:
            keys = {_key(n) for n in row_names(r)}
        # as written, then the company's registered name against the row's trade name (Arbor Analytics Co., Ltd.)
        for index in (self.by_name, self.by_core):
            hits = [(k, c) for k in keys if k in index for c in index[k]]
            for _, c in hits:
                shared = [k for k, x in hits if x is c]
                if len(shared) > 1 or _borne_out(c, r, shared[0]):
                    return c
        cores = r.get("_cores")
        if cores is None:
            cores = {c for c in (core_name(n) for n in row_names(r)) if c}
        # registered names on both sides. Never the row's registered name against a name the company is known by:
        # a group's arm abroad is often registered under the bare group name (Northwind Japan as Northwind
        # Corporation), and the group name is how the user knows their own arm of it (2026-12-16)
        for k in cores:
            if k in self.by_core:
                return self.by_core[k][0]
        return None


# ---- the copies: shipped, and downloaded ----------------------------------------------------------------------

class Directory:
    def __init__(self, cache_dir: Path | None, *, bundled: Path = BUNDLED, remote: str = REMOTE,
                 fetch: Callable[[str], bytes] = _fetch, log: Callable[[str], None] | None = None):
        self.bundled = Path(bundled)
        self.cache = Path(cache_dir) / "directory" if cache_dir else None
        self.remote = remote
        self.fetch = fetch
        self.log = log or self._log_file
        self.lock = threading.Lock()
        self._reading = threading.Lock()   # one reads the files at a time: two questions at once read them all twice
        self._rows: dict[str, list[dict]] = {}   # code -> records, read once
        self._index: dict | None = None
        self.checking = False
        self._no_logo: dict[str, float] = {}   # logo file -> when it may be asked for again

    def _log_file(self, msg: str) -> None:
        """A failed update is written down quietly, in the cache beside the copy (the last 50 lines)."""
        if not self.cache:
            return
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            p = self.cache / "update.log"
            old = p.read_text(encoding="utf-8").splitlines()[-49:] if p.exists() else []
            p.write_text("\n".join([*old, time.strftime("%Y-%m-%d %H:%M:%S ") + msg]) + "\n", encoding="utf-8")
        except OSError:
            pass

    # which copy: the newer index, and for each country the file that copy has
    def _indexes(self) -> tuple[dict | None, dict | None]:
        b = _read_json(self.bundled / "index.json")
        c = _read_json(self.cache / "index.json") if self.cache else None
        return (b if valid_index(b) else None), (c if valid_index(c) else None)

    def index(self) -> dict:
        with self.lock:
            if self._index is None:
                b, c = self._indexes()
                self._index = c if c and (not b or version(c) > version(b)) else b or {"updated": "", "countries": []}
            return self._index

    def _file(self, code: str) -> Path | None:
        b, c = self._indexes()
        use_cache = c and (not b or version(c) > version(b))
        if use_cache and self.cache and (self.cache / f"{code}.json").exists():
            return self.cache / f"{code}.json"
        p = self.bundled / f"{code}.json"
        return p if p.exists() else None

    def rows(self, code: str) -> list[dict]:
        code = code.lower()
        got = self._rows.get(code)
        if got is not None:
            return got
        with self._reading:
            return self._rows.get(code) or self._read_rows(code)

    def _read_rows(self, code: str) -> list[dict]:
        p = self._file(code)
        raw = _read_json(p) if p else None
        out: list[dict] = []
        if valid_country(raw):
            fs = raw["fields"]
            for i, r in enumerate(raw["rows"]):
                rec = {f: (r[j] if j < len(r) else None) for j, f in enumerate(fs)}
                if not str(rec.get("name") or "").strip():
                    continue
                rec["country"], rec["id"] = code, f"{code}-{i}"
                names = [str(n) for n in [rec["name"], rec.get("full_name"), *(rec.get("aliases") or [])] if n]
                # worked out here once, not for all 40,000 rows on every search: its industries and nature as the
                # app's own, and its names as keys (all of a row's in one pass)
                rec["_inds"], rec["_nat"] = industries_of(rec), nature_of(rec.get("nature") or "", rec.get("parent") or "")
                rec["_find"] = " ".join(str(x) for x in [*names, rec.get("industry"), rec.get("sub"), rec.get("business"), rec.get("hq"),
                                                         *(n for i in rec["_inds"] for n in strength.industries()[i][:2]),
                                                         *(rec.get("cities") or [])] if x).casefold()
                keys = _key("\0".join(names)).split("\0")
                rec["_keys"] = {k for k in keys if k}
                rec["_cores"] = {c for n, k in zip(names, keys) if _has_form(k) and (c := core_name(n))}
                out.append(rec)
        with self.lock:
            self._rows[code] = out
        return out

    def all_rows(self) -> list[dict]:
        return [r for c in self.index()["countries"] for r in self.rows(c["code"])]


    def get(self, rid: str) -> dict:
        code = str(rid or "").split("-")[0].lower()
        if len(code) == 2:
            for r in self.rows(code):
                if r["id"] == rid:
                    return r
        raise KeyError(rid)

    # ---- finding ----
    def search(self, q: str = "", *, country: str = "", industry: str = "", nature: str = "", careers: bool = False,
               offset: int = 0, limit: int = PAGE, mine: Matcher | None = None, unadded: bool = False) -> dict:
        """Rows matching every filter, and the counts the filters offer for what the others leave. With `mine` (the
        user's list), how many of the rows found are on it (`added`); `unadded` leaves those out."""
        codes = [c["code"] for c in self.index()["countries"]]
        country = country.lower() if country.lower() in codes else ""
        words = [w for w in str(q or "").casefold().split() if w]
        base = [r for code in ([country] if country else codes) for r in self.rows(code)
                if all(w in r["_find"] for w in words) and (not careers or r.get("campus_site"))]
        is_in = lambda r: not industry or industry in (r.get("industries") or [])  # noqa: E731
        hits = [r for r in base if is_in(r) and (not nature or r["_nat"] == nature)]
        added = None   # of the rows the filters leave, how many are on the user's list (shown, or left out)
        if mine is not None:
            on = {id(r) for r in hits if mine.find(r)}
            added = len(on)
            if unadded:
                hits = [r for r in hits if id(r) not in on]
                base = [r for r in base if not mine.find(r)]
        inds: dict[str, int] = {}
        for r in base:
            if not nature or r["_nat"] == nature:
                for i in r["_inds"]:
                    inds[i] = inds.get(i, 0) + 1
        nats: dict[str, int] = {}
        for r in base:
            if is_in(r):
                n = r["_nat"]
                nats[n] = nats.get(n, 0) + 1
        offset = max(0, int(offset or 0))
        return {"total": len(hits), "offset": offset, "rows": hits[offset:offset + max(1, min(int(limit or PAGE), MOST))],
                "industries": sorted(inds.items(), key=lambda x: (-x[1], x[0])), "natures": nats, "added": added}

    def matches(self, q: str, limit: int = 10) -> list[dict]:
        """For the AI's command: a whole name or alias first, then rows that contain every word."""
        k = _key(q)
        rows = self.all_rows()
        exact = [r for r in rows if k and k in r["_keys"]]
        return (exact or self.search(q, limit=limit)["rows"])[:limit]

    # ---- logos ----
    def logo(self, name: str) -> Path | None:
        """A row's logo picture, by its file name in the database (docs/logos/): from the cache, else downloaded into it
        the first time it is shown. 27,000 pictures are too many to ship with the app. None when it can't be had now;
        an address that failed is left alone for ten minutes, so a page of rows offline doesn't ask over and over."""
        if not self.cache or not LOGO_FILE.fullmatch(str(name or "")):
            return None
        p = self.cache / "logos" / name
        if p.is_file():
            return p
        if self.fetch is _fetch and os.environ.get("STUDIO_LOGOS") == "off":   # tests: never the network
            return None
        if time.monotonic() < self._no_logo.get(name, 0):
            return None
        try:
            data = self.fetch(urllib.parse.urljoin(self.remote, "../logos/") + name)
            if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
                raise ValueError("not a WebP picture")
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(f"{name}.{threading.get_ident()}.tmp")
            tmp.write_bytes(data)
            atomic_replace(tmp, p)
            return p
        except Exception:  # noqa: BLE001  (offline, GitHub cut off): the row shows no logo
            self._no_logo[name] = time.monotonic() + 600
            return None

    # ---- keeping up to date ----
    def _stamp(self) -> Path | None:
        return self.cache / "checked" if self.cache else None

    def due(self, now: float | None = None) -> bool:
        s = self._stamp()
        if not s:
            return False
        try:
            last = float(s.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            last = 0
        return (now or time.time()) - last >= CHECK_EVERY

    def check(self, *, force: bool = False) -> dict:
        """Reads index.json on GitHub (at most once a day unless `force`); when it is newer than the copy in use,
        downloads the country files that changed into the cache. Returns what happened; a failure is logged, never
        raised."""
        if not self.cache or (not force and not self.due()):
            return {"checked": False}
        self.checking = True
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            self._stamp().write_text(str(time.time()), encoding="utf-8")
            remote = json.loads(self.fetch(self.remote + "index.json").decode("utf-8"))
            if not valid_index(remote):
                raise ValueError("index.json is not in the expected shape")
            cur = self.index()
            if version(remote) <= version(cur):
                return {"checked": True, "updated": False}
            was = {c["code"]: c for c in cur.get("countries") or []}
            got: dict[str, bytes] = {}
            for c in remote["countries"]:
                old = was.get(c["code"])
                held = self._file(c["code"])
                if old and sha_of(c) and held and matches_sha(held.read_bytes(), sha_of(c)):
                    continue   # this country's file is the one in hand (checked by its bytes, not the old index)
                data = self.fetch(self.remote + f"{c['code']}.json")
                if not matches_sha(data, sha_of(c)):
                    raise ValueError(f"{c['code']}.json does not match its sha")
                if not valid_country(json.loads(data.decode("utf-8"))):
                    raise ValueError(f"{c['code']}.json is not in the expected shape")
                got[c["code"]] = data
            # the files a newer index keeps from the bundle are copied too, so the cache is one whole copy
            for c in remote["countries"]:
                if c["code"] not in got:
                    p = self._file(c["code"])
                    if p and p.parent != self.cache:
                        got[c["code"]] = p.read_bytes()
            for code, data in got.items():
                tmp = self.cache / f"{code}.json.tmp"
                tmp.write_bytes(data)
                atomic_replace(tmp, self.cache / f"{code}.json")
            tmp = self.cache / "index.json.tmp"
            tmp.write_text(json.dumps(remote, ensure_ascii=False), encoding="utf-8")
            atomic_replace(tmp, self.cache / "index.json")   # last: the files it names are all in place
            with self.lock:
                self._rows.clear()
                self._index = None
            return {"checked": True, "updated": True, "countries": sorted(got)}
        except Exception as e:  # noqa: BLE001  (offline, GitHub cut off, a file half-written upstream)
            self.log(f"employer directory: no update ({type(e).__name__}: {e})")
            return {"checked": True, "error": str(e)}
        finally:
            self.checking = False

    def check_later(self, delay: float = 20.0, on_update: Callable[[], None] | None = None) -> None:
        """The day's check off the start, on a thread of its own: the window never waits for it."""
        if os.environ.get("STUDIO_DIRECTORY_UPDATE", "on") == "off" or not self.due():
            return

        def run() -> None:
            time.sleep(delay)
            r = self.check()
            if r.get("updated") and on_update:
                on_update()
        threading.Thread(target=run, daemon=True, name="hunt-directory-update").start()


# where the directory's own figures come from: one of these in a company's facts may be renewed by a newer directory
OURS = ("https://emweb.securities.eastmoney.com/", "https://www.wikidata.org/wiki/", "https://gu.qq.com/", quotes.TENCENT, "https://www.asx.com.au/markets/company/", "https://baike.baidu.com/item/",
        "https://finance.naver.com/item/", "https://money.tmx.com/", "https://www.nzx.com/companies/", "https://live.euronext.com/")


def newer_facts(company: dict, rec: dict) -> dict:
    """What a newer directory adds to a company's strength: a figure it lacks, or a later year's in place of one that
    came from the directory too. One the user typed or the AI read elsewhere stays (user, 2026-12-23)."""
    have, new = company.get("facts") or {}, facts_of(rec)
    if bool(have.get("group")) != bool(new.get("group")) and any(have.get(k) for k in strength.FIGURES):
        return {}   # the group's figures never stand beside the company's own
    kept, out = set(company.get("kept") or []), {}
    for k in strength.FIGURES:
        a, b = have.get(k) or {}, new.get(k) or {}
        if not b.get("source") or "facts." + k in kept or (k == "cap" and have.get("listed") == "no"):
            continue
        if not a or (str(a.get("source") or "").startswith(OURS) and str(b.get("as_of") or "") > str(a.get("as_of") or "")):
            out[k] = b
    if "revenue" in out and "facts.growth" not in kept:   # the growth is that year's
        out["growth"] = new.get("growth")
    for k in ("listed", "ticker", "founded", "standing", "group", "funding"):
        if new.get(k) and not have.get(k) and "facts." + k not in kept and not (k == "ticker" and have.get("listed") == "no"):
            out[k] = new[k]
    return out


def public(rec: dict) -> dict:
    """A record for the window or the AI: no search keys."""
    return {k: v for k, v in rec.items() if not k.startswith("_")}
