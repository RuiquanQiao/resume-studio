"""What a company is in, and how strong it is, as data rather than a paragraph (user, 2026-12-22).

`industries`: up to 6 ids of one shared list (jobhunt/data/industries.tsv, the campus-employers database's own), the
main one first, so a table can be grouped and the directory filtered by them. Who owns a company is its `nature`
(jobhunt/natures.py), never an industry. `industry`, free text, says the business in words.

`facts`: the points a company's strength is judged by, each its own value (FIGURES, TEXTS, `listed`, `standing`).
A figure carries what it is measured in, when it is from and where it was read:
  {"listed": "yes", "ticker": "深交所 300750", "founded": 2011, "growth": 17.0, "standing": ["global500"],
   "employees": {"value": 185839, "as_of": "2025-12", "source": "https://…"},
   "revenue": {"value": 423701834000, "currency": "CNY", "as_of": "2025", "source": "https://…"}, "group": false}
`group` says the figures are the group's it belongs to (a foreign company's local arm). An unlisted company has
`valuation` and `funding` where a listed one has `cap`. Nothing is worked out or guessed here.
"""
from __future__ import annotations

import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

FILE = Path(__file__).resolve().parent / "data" / "industries.tsv"
MONEY = ["cap", "valuation", "revenue", "profit", "assets"]
FIGURES = ["employees", *MONEY]
PLAIN = ["listed", "ticker", "founded", "growth", "funding", "standing", "group"]
KEYS = [*PLAIN, *FIGURES]
# what each says, for the window and the AI
NAMES = {"listed": "Listed", "ticker": "Stock exchange and code", "founded": "Founded", "employees": "Employees", "cap": "Market value",
         "valuation": "Valuation", "funding": "Funding", "revenue": "Revenue", "profit": "Net profit", "assets": "Total assets",
         "growth": "Revenue growth", "standing": "Standing", "group": "Figures of its group"}
# id, 中文, English
STANDING = [
    ("global500", "《财富》世界 500 强", "Fortune Global 500"), ("little_giant", "专精特新“小巨人”", "National “Little Giant” firm"),
    ("single_champion", "制造业单项冠军", "Manufacturing Single Champion"), ("sp500", "标普 500 成份股", "S&P 500"),
    ("ftse100", "富时 100 成份股", "FTSE 100"), ("dax40", "德国 DAX 成份股", "DAX 40"), ("nikkei225", "日经 225 成份股", "Nikkei 225"),
    ("asx200", "澳交所 200 成份股", "ASX 200"), ("hsi", "恒生指数成份股", "Hang Seng Index"),
    ("double_first_class", "双一流", "Double First-Class"), ("985", "985 工程", "Project 985"), ("211", "211 工程", "Project 211"),
    ("russell_group", "罗素大学集团", "Russell Group"), ("group_of_eight", "澳大利亚八校联盟", "Group of Eight"),
    ("ivy_league", "常春藤联盟", "Ivy League"), ("big_four", "四大会计师事务所", "Big Four"), ("mbb", "MBB 战略咨询", "MBB"),
    ("magic_circle", "魔术圈律所", "Magic Circle"),
]
STANDING_IDS = [s[0] for s in STANDING]


@lru_cache(maxsize=1)
def industries() -> dict[str, tuple[str, str, str]]:
    """id -> (中文, English, group), in the list's order."""
    out = {}
    for line in FILE.read_text(encoding="utf-8").splitlines():
        p = line.split("\t")
        if len(p) == 4 and not line.startswith("#"):
            out[p[0]] = (p[1], p[2], p[3])
    return out


@lru_cache(maxsize=1)
def _by_name() -> dict[str, str]:
    return {n.casefold(): i for i, (zh, en, _) in industries().items() for n in (i, zh, en)}


def industry_name(iid: str, lang: str = "en") -> str:
    x = industries().get(iid)
    return (x[0] if lang.startswith("zh") else x[1]) if x else iid


def standing_name(sid: str, lang: str = "en") -> str:
    return next(((zh if lang.startswith("zh") else en) for i, zh, en in STANDING if i == sid), sid)


def clean_industries(v: Any) -> list[str]:
    """Ids of the list, by id or by either name; anything else is refused, naming it."""
    xs = re.split(r"[,，、;；]", v) if isinstance(v, str) else v or []
    out, odd = [], []
    for x in xs:
        s = str(x or "").strip()
        if s:
            i = _by_name().get(s.casefold())
            (out if i else odd).append(i or s)
    if odd:
        raise ValueError(f"Not in the list of industries: {', '.join(odd)}. Its ids: {', '.join(industries())}")
    return list(dict.fromkeys(out))[:6]


def _number(v: Any) -> float | int | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, str):
        v = v.replace(",", "").replace("，", "").strip()
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(n):
        return None
    return int(n) if n == int(n) else n


def _figure(key: str, v: Any) -> dict | None:
    v = v if isinstance(v, dict) else {"value": v}
    if v.get("value") in (None, ""):
        return None
    n = _number(v.get("value"))
    if n is None or (n < 0 and key != "profit") or abs(n) > 1e16:
        raise ValueError(f"facts.{key}: value must be a plain number (423700000000, not \"4,237亿\"), got {v.get('value')!r}")
    out: dict = {"value": n}
    if key in MONEY:
        cur = str(v.get("currency") or "").strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", cur):
            raise ValueError(f"facts.{key}: needs its currency, as a three-letter code (CNY, USD, AUD…)")
        out["currency"] = cur
    as_of = str(v.get("as_of") or "").strip()
    if as_of:
        if not re.fullmatch(r"(19|20)\d\d(-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?", as_of):
            raise ValueError(f"facts.{key}: as_of is a year, month or day (2025, 2025-12, 2026-12-21), got {as_of!r}")
        out["as_of"] = as_of
    src = str(v.get("source") or "").strip()
    if re.match(r"https?://\S+$", src):
        out["source"] = src[:500]
    return out


def clean_facts(v: Any) -> dict:
    """The points sent, checked; a point sent empty comes out as None (taken off by `merge`). An unknown one is refused."""
    if not isinstance(v, dict):
        raise ValueError("facts is an object: " + ", ".join(KEYS))
    odd = [k for k in v if k not in KEYS]
    if odd:
        raise ValueError(f"facts has no {', '.join(map(str, odd))}: it takes " + ", ".join(KEYS))
    out: dict = {}
    for k, x in v.items():
        if k in FIGURES:
            out[k] = _figure(k, x)
        elif k == "listed":
            s = {True: "yes", False: "no"}.get(x, str(x or "").strip().lower()) if isinstance(x, bool) else str(x or "").strip().lower()
            if s not in ("", "yes", "no"):
                raise ValueError("facts.listed is yes, no or empty (not known)")
            out[k] = s or None
        elif k in ("ticker", "funding"):
            out[k] = re.sub(r"\s+", " ", str(x or "")).strip()[:120] or None
        elif k == "founded":
            n = _number(x)
            if n is not None and not (isinstance(n, int) and 1000 <= n <= 2100) or (n is None and x not in (None, "")):
                raise ValueError(f"facts.founded is a year, got {x!r}")
            out[k] = n
        elif k == "growth":
            n = _number(str(x).rstrip("%")) if x not in (None, "") else None
            if n is None and x not in (None, ""):
                raise ValueError(f"facts.growth is a percentage as a number (17 or -3.5), got {x!r}")
            out[k] = n
        elif k == "standing":
            xs = [str(s).strip() for s in (re.split(r"[,，、]", x) if isinstance(x, str) else x or []) if str(s).strip()]
            bad = [s for s in xs if s not in STANDING_IDS]
            if bad:
                raise ValueError(f"facts.standing has no {', '.join(bad)}: it takes {', '.join(STANDING_IDS)}")
            out[k] = list(dict.fromkeys(xs)) or None
        elif k == "group":
            out[k] = True if x else None
    return out


def merge(old: Any, new: dict) -> dict:
    """The points a company has with those sent put in; a point sent empty is taken off, one not sent stays."""
    out = {**(old if isinstance(old, dict) else {}), **new}
    return {k: out[k] for k in KEYS if out.get(k) not in (None, "", [])}


def unsourced(facts: dict) -> list[str]:
    return [k for k in FIGURES if facts.get(k) and not facts[k].get("source")]


def amount(n: float, lang: str = "en") -> str:
    """423701834000 -> 4,237 亿 / 423.7 billion."""
    zh = lang.startswith("zh")
    a = abs(n)
    for size, zh_u in ((1e12, "万亿"), (1e8, "亿"), (1e4, "万")) if zh else ((1e12, "trillion"), (1e9, "billion"), (1e6, "million")):
        if a >= size:
            x = n / size
            return f"{x:,.0f}" + f" {zh_u}" if abs(x) >= 1000 else f"{float(f'{x:.4g}'):,g} {zh_u}"
    return f"{n:,.0f}"


def say(facts: dict) -> list[str]:
    """One line per point, for the AI (`show`)."""
    out = []
    for k in KEYS:
        v = facts.get(k)
        if not v:
            continue
        if k in FIGURES:
            text = " ".join(x for x in (v.get("currency") if k in MONEY else "", amount(v["value"]) if k in MONEY else f"{v['value']:,}") if x)
            out.append(f"{k}: {text}" + (f" ({v['as_of']})" if v.get("as_of") else "") + (f"  [{v['source']}]" if v.get("source") else "  [no source]"))
        else:
            out.append(f"{k}: " + (", ".join(v) if isinstance(v, list) else f"{v}%" if k == "growth" else "yes" if v is True else str(v)))
    return out


def catalog(lang: str) -> dict:
    """What the window picks from, in its language."""
    return {"industries": [{"id": i, "name": industry_name(i, lang), "group": g} for i, (_, _, g) in industries().items()],
            "standing": [{"id": i, "name": standing_name(i, lang)} for i in STANDING_IDS]}


def help_text() -> str:
    return "\n".join([
        "Industries (ids; 1 to 4, the main one first; what the company does, never who owns it):",
        "  " + "; ".join(f"{i} ({zh})" for i, (zh, _, _) in industries().items()),
        "Facts, each only when you read it somewhere:",
        "  listed: yes | no; ticker: exchange and code (\"NASDAQ: XHT\"); founded: year; growth: revenue against the year before, in %;",
        "  funding: latest round and month (\"D 轮（2026-03）\"); group: true when the figures are the parent group's;",
        f"  {', '.join(FIGURES)}: {{\"value\": a plain number in full, \"currency\": \"CNY\" (money only), \"as_of\": \"2025\", \"source\": \"https://…\"}};",
        "  cap is a listed company's market value, valuation an unlisted one's; revenue, profit and assets: the last full year's;",
        "  standing: " + ", ".join(f"{i} ({en})" for i, _, en in STANDING)])
