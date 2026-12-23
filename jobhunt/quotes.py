"""Market values as they are now, for the listed companies on the user's list and in the directory (user, 2026-12-23:
a market value changes every day, so it is read when it is shown, never kept as a fact).

From Tencent's public quote page (qt.gtimg.cn: Shanghai, Shenzhen, Beijing, Hong Kong, New York, London, Tokyo) and the
ASX's own (Sydney): no key, no sign-in, nothing of the user's is sent but the codes asked for. Neither promises to stay:
when one doesn't answer, the figure kept with the company shows, with its own date.

`Quotes.lay(facts, names)` gives a company's facts with today's value in them. The files are never changed by it: a
quote lives in the cache only. A value the user typed (`kept`) stays the one shown.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

from core.atomic import replace

FRESH = 15 * 60          # a value read this recently is not asked for again
AGAIN = 6 * 3600         # one a source doesn't know
KEEP = 7 * 86400         # older than this it says nothing about today: the company's own dated figure shows
TENCENT = "https://qt.gtimg.cn/q="
ASX = "https://asx.api.markitdigital.com/asx-research/1.0/companies/{}/header"
UA = {"User-Agent": "Mozilla/5.0"}


def codes(ticker: str) -> list[str]:
    """The listings a ticker names, as quote codes: 上交所 600519 -> sh600519; NASDAQ: AAPL -> usAAPL; LSE TSCO -> ukTSCO."""
    out = []
    for part in re.split(r"[；;,，/、]", str(ticker or "")):
        if re.search(r"[(（]", part):   # "SEHK 0002 (CLP Holdings)": its parent's listing
            continue
        m = re.search(r"(?<!\d)(\d{6})(?!\d)", part)
        if m and re.search(r"上交所|深交所|北交所|上证|深证|SSE|SZSE|BSE|\.(?:SH|SS|SZ|BJ)\b|科创板|创业板", part, re.I):
            c = m.group(1)
            out.append(("bj" if c.startswith("92") or c[0] in "48" else "sh" if c[0] in "69" else "sz") + c)
            continue
        m = re.search(r"(?:港交所|SEHK|HKEX)\D*(\d{1,5})(?!\d)", part, re.I) or re.search(r"(?<!\d)(\d{4,5})\.HK\b", part, re.I)
        if m:
            out.append("hk" + m.group(1).zfill(5))
            continue
        m = re.search(r"(?:纳斯达克|纽交所|美交所|美股|NYSE(?: American| Arca)?|Nasdaq)[\s:：]*([A-Z][A-Z.\-]{0,5})\b", part, re.I)
        if m:
            out.append("us" + m.group(1).upper().replace("-", "."))
            continue
        m = re.search(r"(?:伦交所|伦敦(?:证交所)?|LSE|LON)[\s:：]+([A-Z0-9][A-Z0-9.]{0,5})", part)
        if m:
            c = m.group(1).rstrip(".")
            out.append("uk" + c + ("." if len(c) < 3 else ""))   # London writes a two-letter code with a dot (BP.)
            continue
        m = re.search(r"(?:东京(?:证交所)?|东证|TSE|TYO|JPX)\D{0,3}(\d[0-9A-Z]{3})\b", part)
        if m:
            out.append("jp" + m.group(1))
            continue
        m = re.search(r"(?:澳交所|ASX)[\s:：]+([A-Z0-9]{3})\b", part)
        if m:
            out.append("au" + m.group(1))
    return list(dict.fromkeys(out))


def page(code: str) -> str:
    """Where a person can look the figure up."""
    m, c = code[:2], code[2:]
    return (f"https://www.asx.com.au/markets/company/{c}" if m == "au" else f"https://gu.qq.com/{code}/gp" if m in ("sh", "sz", "bj", "hk", "us")
            else TENCENT + code)


def _get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=12) as r:
        return r.read(2_000_000)


def _num(s: str) -> float:
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def read_tencent(text: str) -> dict[str, dict]:
    """code -> {value, currency, day, names}. The value is field 45, in 亿; London's in pence."""
    out = {}
    for code, body in re.findall(r'v_([a-z]{2}[0-9A-Z.]+)="([^"]*)"', text):
        f = body.split("~")
        if len(f) < 47:
            continue
        cap, m = _num(f[45]) * 1e8, code[:2]
        cur = {"sh": "CNY", "sz": "CNY", "bj": "CNY", "hk": "HKD", "us": "USD", "jp": "JPY"}.get(m, "")
        if m == "uk":
            unit = f[35].strip()   # what the price is in: GBX (pence), else a currency
            cap, cur = (cap / 100, "GBP") if unit in ("GBX", "GBp") else (cap, unit)
        day = re.sub(r"\D", "", f[30])[:8]
        if cap > 0 and re.fullmatch(r"[A-Z]{3}", cur) and len(day) == 8:
            out[code] = {"value": round(cap), "currency": cur, "day": f"{day[:4]}-{day[4:6]}-{day[6:]}", "names": [f[1], f[46]]}
    return out


def _plain(s: Any) -> str:
    s = re.sub(r"[(（].*?[)）]", "", str(s or "")).casefold()
    s = re.sub(r"^\*?s?\*?st(?=[\u4e00-\u9fff])", "", s)   # an exchange's warning mark: *ST超华
    s = re.sub(r"\b(the|incorporated|inc|corporation|corp|company|co|limited|ltd|plc|holdings?|group|llc|sa|nv|ag|se|class [a-c]|com)\b\.?", " ", s)
    s = re.sub(r"(股份)?有限(责任)?公司|控股|集团|股份|-sw$|-w$|-s$", "", s)
    return re.sub(r"[\W_]+", "", s)


def same(names: Iterable[str], quoted: Iterable[str]) -> bool:
    """The listing is the company's own, not that of a parent it was written under."""
    a, b = {_plain(x) for x in names} - {""}, {_plain(x) for x in quoted} - {""}
    return any(x == y or (min(len(x), len(y)) >= (2 if re.search(r"[\u4e00-\u9fff]", x + y) else 4) and (x.startswith(y) or y.startswith(x))) for x in a for y in b)


class Quotes:
    def __init__(self, cache_dir: Path | None, *, fetch: Callable[[str], bytes] = _get, on_change: Callable[[], None] | None = None):
        self.file = Path(cache_dir) / "quotes.json" if cache_dir else None
        self.fetch, self.on_change = fetch, on_change
        self.lock, self.busy = threading.Lock(), False
        self.wanted: set[str] = set()
        self.off = fetch is _get and os.environ.get("STUDIO_QUOTES") == "off"   # tests: never the network
        try:
            d = json.loads(self.file.read_text(encoding="utf-8")) if self.file else {}
        except (OSError, ValueError):
            d = {}
        self.known: dict[str, dict] = d if isinstance(d, dict) else {}

    def due(self, cs: Iterable[str]) -> list[str]:
        now = time.time()
        return [c for c in dict.fromkeys(cs) if now - (q := self.known.get(c) or {}).get("at", 0) > (FRESH if q.get("value") else AGAIN)]

    def read(self, cs: list[str]) -> bool:
        """Asks for these now; True when a value shown changed. A source that doesn't answer leaves what is known."""
        got: dict[str, dict] = {}
        asked: list[str] = []
        ten = [c for c in cs if c[:2] != "au"]
        for i in range(0, len(ten), 60):
            part = ten[i:i + 60]
            try:
                got.update(read_tencent(self.fetch(TENCENT + ",".join(part)).decode("gbk", "replace")))
                asked += part
            except OSError:
                break
        for c in (c for c in cs if c[:2] == "au"):
            try:
                d = json.loads(self.fetch(ASX.format(c[2:]))).get("data") or {}
                asked.append(c)
                if _num(d.get("marketCap")) > 0:
                    got[c] = {"value": round(_num(d["marketCap"])), "currency": "AUD", "day": time.strftime("%Y-%m-%d"), "names": [d.get("displayName") or ""]}
            except (OSError, ValueError):
                continue
        now, changed = time.time(), False
        with self.lock:
            for c in asked:
                old, new = self.known.get(c) or {}, got.get(c)
                if new and (float(f"{new['value']:.4g}"), new["day"]) != (float(f"{old.get('value', 0):.4g}"), old.get("day")):
                    changed = True
                self.known[c] = {**(new or old), "at": now}
            if self.file and asked:
                try:
                    self.file.parent.mkdir(parents=True, exist_ok=True)
                    tmp = self.file.with_suffix(".tmp")
                    tmp.write_text(json.dumps(self.known, ensure_ascii=False), encoding="utf-8")
                    replace(tmp, self.file)
                except OSError:
                    pass
        return changed

    def want(self, cs: Iterable[str], wait: float = 0) -> None:
        """Reads what is due on a thread of its own; `wait`: how long the caller holds its answer for it (seconds)."""
        if self.off:
            return
        with self.lock:
            self.wanted |= set(cs)
            if self.busy or not self.due(self.wanted):
                return
            self.busy = True
        done = threading.Event()
        late = {"y": False}

        def run() -> None:
            changed = False
            try:
                while True:
                    with self.lock:
                        cs, self.wanted = self.due(self.wanted), set()
                        if not cs:
                            self.busy = False
                            break
                    changed = self.read(cs) or changed
            except Exception:  # noqa: BLE001 (an answer in another shape: what is known stays)
                self.busy = False
            done.set()
            if changed and self.on_change and (late["y"] or not wait):
                self.on_change()
        threading.Thread(target=run, daemon=True, name="hunt-quotes").start()
        if wait and not done.wait(wait):
            late["y"] = True

    def lay(self, facts: dict | None, names: Iterable[str], kept: Iterable[str] = ()) -> dict:
        """The facts with the market value as last quoted, when the listing is the company's own."""
        f = dict(facts or {})
        if f.get("listed") == "no" or not f.get("ticker") or (f.get("cap") and "facts.cap" in set(kept)):
            return f
        names = list(names)
        for c in codes(f["ticker"]):
            q = self.known.get(c) or {}
            if q.get("value") and time.time() - q["at"] < KEEP and q["day"] >= str((f.get("cap") or {}).get("as_of") or "") \
                    and (f.get("cap") or same(names, q.get("names") or [])):
                f["cap"] = {"value": q["value"], "currency": q["currency"], "as_of": q["day"], "source": page(c), "live": True}
                break
        return f
