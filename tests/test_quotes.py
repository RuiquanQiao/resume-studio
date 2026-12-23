"""jobhunt/quotes.py (2026-12-23): a market value is read when it is shown, and never replaces what the user typed."""
from __future__ import annotations

import time

from jobhunt import directory
from jobhunt.quotes import Quotes, codes, read_tencent, same


def line(code, name, cap, day, en="", unit=""):
    f = [""] * 60
    f[0], f[1], f[30], f[35], f[45], f[46] = "1", name, day, unit, cap, en
    return f'v_{code}="{"~".join(f)}";\n'


def test_a_ticker_as_people_write_it_gives_its_listings():
    for text, want in {"深交所 300750": ["sz300750"], "上交所科创板 688167": ["sh688167"], "北交所 920002": ["bj920002"],
                       "上交所 601398；港交所 1398": ["sh601398", "hk01398"], "港交所 09995 / 上交所 688331": ["hk09995", "sh688331"],
                       "SEHK 0005": ["hk00005"], "NASDAQ: AAPL": ["usAAPL"], "NYSE BRK-B": ["usBRK.B"], "LSE TSCO": ["ukTSCO"], "LSE BP": ["ukBP."],
                       "TSE 7203": ["jp7203"], "TSE 285A": ["jp285A"], "ASX BHP": ["auBHP"], "SEHK 0002 (CLP Holdings)": [], "": [],
                       "KRX 005930": ["kr005930"], "KOSDAQ 0009K0": ["kr0009K0"], "TSX GIB.A, NYSE GIB": ["caGIB.A", "usGIB"], "TSXV PNG": ["caPNG"], "NZX FPH": ["nzFPH"],
                       "Euronext Paris OR": ["euOR"], "Borsa Italiana ENI": ["euENI"], "NYSE IBM (parent)": [],
                       "XETRA SAP": [], "600519": []}.items():
        assert codes(text) == want, text


def test_an_answer_is_read_in_its_own_currency():
    got = read_tencent(line("sh600519", "贵州茅台", "19127.50", "20261223114226") + line("ukHSBA", "汇丰控股", "205130.36824", "2026-12-22 17:15:00", "HSBC Holdings Plc", "GBX")
                       + line("hk00005", "汇丰控股", "21206.4733", "2026/12/23 11:29:39") + 'v_pv_none_match="1";')
    assert got["sh600519"]["value"] == 1912750000000 and got["sh600519"]["currency"] == "CNY" and got["sh600519"]["day"] == "2026-12-23"
    assert got["ukHSBA"]["currency"] == "GBP" and round(got["ukHSBA"]["value"] / 1e9) == 205 and got["hk00005"]["currency"] == "HKD"
    assert len(got) == 3


def quotes(tmp_path, answer, **kw):
    asked = []

    def fetch(url):
        asked.append(url)
        if isinstance(answer, Exception):
            raise answer
        return answer.encode("gbk")
    q = Quotes(tmp_path, fetch=fetch, **kw)
    q.asked = asked
    return q


OLD = {"listed": "yes", "ticker": "上交所 600519", "cap": {"value": 5, "currency": "CNY", "as_of": "2026-12-01", "source": "https://e.com"}}


def test_todays_value_shows_without_touching_the_facts(tmp_path):
    told = []
    q = quotes(tmp_path, line("sh600519", "贵州茅台", "19127.50", "20261223114226"), on_change=lambda: told.append(1))
    q.want(codes(OLD["ticker"]), wait=5)
    cap = q.lay(OLD, ["贵州茅台"])["cap"]
    assert cap["value"] == 1912750000000 and cap["as_of"] == "2026-12-23" and cap["live"] and "gu.qq.com/sh600519" in cap["source"]
    assert OLD["cap"]["value"] == 5
    q.want(codes(OLD["ticker"]), wait=5)
    assert len(q.asked) == 1 and not told                                   # fresh: not asked again; the caller waited, so no event
    assert Quotes(tmp_path, fetch=lambda u: b"").lay(OLD, ["贵州茅台"])["cap"]["value"] == 1912750000000   # after a restart


def test_a_value_the_user_typed_stays(tmp_path):
    q = quotes(tmp_path, line("sh600519", "贵州茅台", "19127.50", "20261223114226"))
    q.read(["sh600519"])
    assert q.lay(OLD, ["贵州茅台"], ["facts.cap"]) == OLD


def test_a_listing_of_another_company_gives_no_value(tmp_path):
    q = quotes(tmp_path, line("sh600028", "中国石化", "7000", "20261223114226"))
    q.read(["sh600028"])
    f = {"listed": "yes", "ticker": "上交所 600028"}
    assert "cap" not in q.lay(f, ["石化盈科"]) and q.lay(f, ["中国石化"])["cap"]["value"] == 700000000000
    assert same(["Tesco"], ["乐购", "Tesco PLC"]) and not same(["Metro Bank"], ["Met"]) and same(["超华科技"], ["*ST超华"])


def test_offline_the_kept_figure_shows(tmp_path):
    q = quotes(tmp_path, OSError("offline"))
    q.want(["sh600519"], wait=5)
    assert q.lay(OLD, ["贵州茅台"]) == OLD
    q.known["sh600519"] = {"value": 9, "currency": "CNY", "day": "2026-12-20", "names": ["贵州茅台"], "at": time.time() - 30 * 86400}
    assert q.lay(OLD, ["贵州茅台"]) == OLD                                    # a month old: not today's


EM = "https://emweb.securities.eastmoney.com/pc_hsf10/pages/index.html?type=web&code=SH600519"
REC = {"name": "贵州茅台", "listed": "上交所 600519", "facts": {"code": "600519.SH", "period": "2026-12", "currency": "CNY", "revenue": 200, "growth": 9.0, "employees": 40, "founded": 1999}}


def test_a_newer_directory_renews_only_its_own_figures():
    c = {"name": "贵州茅台", "kept": ["facts.founded"], "facts": {"listed": "yes", "growth": 3.0,
         "revenue": {"value": 100, "currency": "CNY", "as_of": "2025-12", "source": EM}, "employees": {"value": 7, "as_of": "2024", "source": "https://e.com/report"}}}
    new = directory.newer_facts(c, REC)
    assert new["revenue"]["value"] == 200 and new["growth"] == 9.0 and "employees" not in new and "founded" not in new
    assert directory.newer_facts({**c, "kept": ["facts.revenue"]}, REC).get("revenue") is None
    assert "revenue" not in directory.newer_facts({**c, "facts": {**c["facts"], "revenue": {**c["facts"]["revenue"], "as_of": "2026-12"}}}, REC)
    assert directory.newer_facts({**c, "facts": {**c["facts"], "group": True}}, REC) == {}


def test_seoul_and_toronto_are_read_from_their_own_pages_and_a_listing_without_a_quote_is_not_asked_for(tmp_path):
    asked = []

    def fetch(url):
        asked.append(url)
        if "naver" in url:
            return '{"datas":[{"itemCode":"005930","stockName":"삼성전자","marketValueFullRaw":"1065776590238400","localTradedAt":"2026-12-23T20:00:00+09:00"}]}'.encode()
        return b'{"data":{"getQuoteBySymbol":{"name":"CGI Inc. Class A Subordinate Voting Shares","MarketCap":29000000000,"datetime":"2026-12-23T12:07:57-05:00"}}}'
    q = Quotes(tmp_path, fetch=fetch)
    q.want(["kr005930", "caGIB.A", "nzFPH", "euOR"], wait=5)
    assert len(asked) == 2
    seoul = q.lay({"listed": "yes", "ticker": "KRX 005930"}, ["Samsung Electronics", "삼성전자 주식회사"])["cap"]
    assert seoul["value"] == 1065776590238400 and seoul["currency"] == "KRW" and seoul["as_of"] == "2026-12-23" and "naver" in seoul["source"]
    assert q.lay({"listed": "yes", "ticker": "TSX GIB.A"}, ["CGI"])["cap"]["currency"] == "CAD"
    kept = {"listed": "yes", "ticker": "Euronext Paris OR", "cap": {"value": 9, "currency": "EUR", "as_of": "2026-12-23", "source": "https://live.euronext.com/"}}
    assert q.lay(kept, ["L'Oréal"])["cap"]["value"] == 9 and same(["Société Générale"], ["SOCIETE GENERALE"])
