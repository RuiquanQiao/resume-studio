"""The employer directory (公司库, jobhunt/directory.py): the shipped copy, the daily update from GitHub (stubbed:
never the network), search, and a record mapped into the user's company list."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import ROOT
from jobhunt import directory
from jobhunt.directory import Directory, nature_of, to_company
from jobhunt.store import Hunt, SameCompany

FIELDS = directory.FIELDS


def row(**kw) -> list:
    rec = {f: ([] if f in ("aliases", "cities", "hires", "roles", "industries") else {} if f == "facts" else "") for f in FIELDS}
    rec.update(kw)
    return [rec[f] for f in FIELDS]


CBA = row(name="Commonwealth Bank", full_name="Commonwealth Bank of Australia", aliases=["CBA", "CommBank"],
          nature="au.company", industry="Banking & Financial Services", sub="Major bank", hq="Sydney",
          cities=["Sydney", "Melbourne"], website="https://www.commbank.com.au",
          notes="Graduate programme open to Australian and New Zealand citizens and Australian permanent residents",
          industries=["banking", "asset_management"], business="Retail and business banking", intro="An Australian bank.",
          listed="ASX CBA", facts={"code": "CBA.AX", "employees": 49000, "period": "2025-06", "currency": "AUD", "revenue": 28500000000, "growth": 5.1,
                 "founded": 1911, "standing": ["asx200"]})
APS = row(name="Treasury", nature="au.government", industry="Government & Research", hq="Canberra", cities=["Canberra"],
          notes="Australian citizenship required (APS requirement)")
MARSH = row(name="Marsh Australia", nature="au.company", parent="Marsh McLennan", industry="Insurance", hq="Sydney", industries=["insurance"])
CATL = row(name="宁德时代", full_name="宁德时代新能源科技股份有限公司", aliases=["CATL"], nature="cn.private", industry="新能源",
           sub="动力电池", hq="宁德", cities=["宁德", "上海"], website="https://www.catl.com",
           campus_site="https://catl.zhiye.com/campus", system="北森")


def write_copy(folder: Path, updated: str, countries: dict[str, list[list]], *, sha: bool = False, short: bool = False,
               version: str = "") -> dict:
    """`sha`: each country's whole sha256; `short`: its first 12 hex as "sha"; `version`: the build time."""
    folder.mkdir(parents=True, exist_ok=True)
    idx = {"updated": updated, "countries": [], **({"version": version} if version else {})}
    for code, rows in countries.items():
        data = json.dumps({"fields": FIELDS, "rows": rows}, ensure_ascii=False).encode("utf-8")
        (folder / f"{code}.json").write_bytes(data)
        entry = {"code": code, "employers": len(rows), "careers": 0, "system": 0}
        if sha:
            entry["sha256"] = hashlib.sha256(data).hexdigest()
        if short:
            entry["sha"] = hashlib.sha256(data).hexdigest()[:12]
        idx["countries"].append(entry)
    (folder / "index.json").write_text(json.dumps(idx), encoding="utf-8")
    return idx


class Remote:
    """GitHub raw, played from a folder; every address asked is kept."""
    def __init__(self, folder: Path, fail: bool = False):
        self.folder, self.fail, self.asked = folder, fail, []

    def __call__(self, url: str) -> bytes:
        self.asked.append(url.rsplit("/", 1)[-1])
        if self.fail:
            raise OSError("offline")
        return (self.folder / url.rsplit("/", 1)[-1]).read_bytes()


@pytest.fixture
def hunt(tmp_path: Path) -> Hunt:
    return Hunt(tmp_path / "resume-studio-data")


# ---------------------------------------------------------------- mapping into the user's list
def test_a_record_maps_into_the_fields_a_company_takes():
    rec = dict(zip(FIELDS, CBA))
    got = to_company(rec)
    assert got["name"] == "Commonwealth Bank"
    assert got["aliases"] == ["Commonwealth Bank of Australia", "CBA", "CommBank"]   # the registered name is one too
    assert got["industry"] == "Retail and business banking" and got["industries"] == ["banking", "asset_management"] and got["nature"] == "private"
    assert got["hq"] == "Sydney" and got["places"] == ["Sydney", "Melbourne"]
    assert got["homepage"] == "https://www.commbank.com.au" and "sites" not in got   # a homepage is no careers site
    assert got["note"].startswith("Graduate programme open to Australian")           # who may apply
    cn = to_company(dict(zip(FIELDS, CATL)))
    assert cn["sites"] == [{"url": "https://catl.zhiye.com/campus", "kind": "campus", "system": "北森"}]
    assert cn["nature"] == "cn.private" and cn["aliases"] == ["宁德时代新能源科技股份有限公司", "CATL"]


@pytest.mark.parametrize("code,parent,want", [
    ("cn.central_soe", "", "cn.central_soe"), ("cn.private", "", "cn.private"), ("cn.university", "", "cn.university"),
    ("au.company", "", "private"), ("au.company", "Marsh McLennan", ""),   # a group's arm: left for the AI, never guessed
    ("au.state", "", "soe"), ("sg.government", "", "government"), ("sg.research", "", "academic"),
    ("au.university", "", "au.university"), ("hk.nonprofit", "", "nonprofit"), ("xx.whatever", "", ""), ("", "", ""),
])
def test_a_directory_nature_is_one_of_the_apps_own(code, parent, want):
    from jobhunt import natures
    got = nature_of(code, parent)
    assert got == want and (got == "" or got in natures.IDS)


def test_adding_puts_every_fact_on_the_list_and_never_twice(hunt):
    c = directory.add(hunt, dict(zip(FIELDS, CATL)))
    assert c["name"] == "宁德时代" and c["nature"] == "cn.private" and c["homepage"] == "https://www.catl.com"
    assert c["sites"][0]["url"] == "https://catl.zhiye.com/campus" and c["sites"][0]["system"] == "北森"
    assert c["hq"]["area"] and len(c["places"]) == 2
    with pytest.raises(SameCompany) as e:                       # by its name or one of its other names
        directory.add(hunt, dict(zip(FIELDS, row(name="CATL"))))
    assert e.value.same["id"] == c["id"]
    hunt.add_company({"name": "Commonwealth"})
    with pytest.raises(SameCompany) as e:                       # a close name asks first
        directory.add(hunt, dict(zip(FIELDS, CBA)))
    assert e.value.close and not e.value.same
    assert directory.add(hunt, dict(zip(FIELDS, CBA)), different=True)["name"] == "Commonwealth Bank"
    hunt.add_company({"name": "Marsh"})                         # a region's arm is a company of its own (store._close)
    assert directory.add(hunt, dict(zip(FIELDS, MARSH)))["name"] == "Marsh Australia"


def test_a_city_the_place_list_cant_read_never_stops_the_add(hunt):
    rec = dict(zip(FIELDS, row(name="某某公司", hq=" ", cities=["", "宁德"])))
    c = directory.add(hunt, rec)
    assert c["hq"] is None and [p["area"] for p in c["places"]] and c["name"] == "某某公司"


# ---------------------------------------------------------------- on the user's list already
@pytest.mark.parametrize("name,core", [
    ("上海澄岚网络科技有限公司", "澄岚网络科技"),          # the place in front, the legal form behind
    ("深圳市云栈计算机系统有限公司", "云栈计算机系统"),       # 深圳市 with its 市
    ("云帆机器人(深圳)股份有限公司", "云帆机器人"),          # a bracketed place
    ("宁德时代新能源科技股份有限公司", "时代新能源科技"),      # a trade name starting with a city loses it…
    ("福建宁德时代新能源科技有限公司", "时代新能源科技"),      # …as the same name with its province does: they meet
    ("北京银行股份有限公司", "北京银行"), ("南京银行股份有限公司", "南京银行"),   # never both 银行
    ("Arbor Analytics Co., Ltd.", "arboranalytics"), ("Acme, Inc.", "acme"), ("Bluegum Solutions Pty Ltd", "bluegumsolutions"),
    ("北京大学", ""), ("Northwind Japan", ""), ("长风", ""),     # no legal form: no registered name, matched as written only
    ("中国银行（香港）有限公司", "中国银行（香港）"),          # Hong Kong is no mainland place: an arm of its own
])
def test_a_registered_name_without_its_place_and_legal_form(name, core):
    got = directory.core_name(name)
    assert got == directory._key(core) if core else got == ""


def test_a_company_added_by_another_name_shows_as_on_the_list(hunt):
    clear = hunt.add_company({"name": "澄岚游戏", "aliases": ["上海澄岚网络科技有限公司"]})
    arbor = hunt.add_company({"name": "Arbor", "aliases": ["Arbor Analytics Co., Ltd."]})
    north = hunt.add_company({"name": "Northwind 中国", "aliases": ["Northwind"]})
    hua = hunt.add_company({"name": "华拓技术"})
    m = directory.Matcher(hunt.companies())
    rec = lambda **kw: dict(zip(FIELDS, row(**kw)))  # noqa: E731
    assert m.find(rec(name="澄岚网络", full_name="澄岚网络科技有限公司"))["id"] == clear["id"]   # registered names, both sides
    assert m.find(rec(name="Arbor Analytics"))["id"] == arbor["id"]                      # the list's registered name
    assert m.find(rec(name="上海澄岚")) is None                                              # a trade name alone: not certain
    assert m.find(rec(name="Northwind Japan", full_name="Northwind Corporation")) is None           # a group's arm, registered bare
    assert m.find(rec(name="华拓精密", aliases=["华拓", "Huatuo"])) is None                 # close, and another employer
    assert m.find(rec(name="华拓技术"))["id"] == hua["id"] and m.find(rec(name="NORTHWIND"))["id"] == north["id"]


@pytest.mark.parametrize("mine,other,arms", [
    # (company, its other names), rows of other employers that share a short name, rows of its own arms
    (("PwC China", ["普华永道中国 (PwC China)", "普华永道", "PwC"]),
     [("Power and Water Corporation", ["PWC", "Power and Water"])],
     [("PwC Italy", ["PricewaterhouseCoopers S.p.A.", "PwC", "普华永道意大利"]), ("PwC Japan (Audit)", ["PwC Aarata", "普华永道"]), ("PwC", ["普华永道"])]),
    (("Metro Finance", ["Metro", "Metrofin"]),
     [("Metro Inc.", ["Metro", "Food Basics"]), ("Metro", ["METRO AG", "麦德龙"]), ("DMGT", ["Daily Mail", "Metro"])], []),
    (("京东", ["JD.com", "JD", "京东集团"]), [("JD Sports Fashion", ["JD Sports Fashion plc", "JD", "JD Group"])], [("JD.com Hong Kong", ["京东", "JD"])]),
    (("蔚来", ["NIO Inc.", "NIO"]), [("Northern Ireland Office", ["NIO"])], [("NIO Deutschland", ["NIO GmbH", "NIO"])]),
    (("北京大学", ["北大", "Peking University", "PKU"]), [("Hokkaido University", ["Hokudai", "北大", "北海道大学"])], []),
    (("Coles", ["Coles Group Limited", "Coles Group"]), [("Indigo", ["Chapters", "Coles"])], [("Coles Group", ["Coles"])]),
    (("SGS通标", ["SGS S.A.", "SGS", "SGS-CSTC"]), [("SGS Economics & Planning", ["SGS"])], [("SGS Netherlands", ["SGS Nederland B.V.", "SGS", "通标"])]),
    (("小米集团", ["Xiaomi Corporation", "小米", "Xiaomi"]), [], [("Xiaomi Italy", ["Xiaomi Technology Italy S.r.l.", "小米"])]),
    (("Shopee研发中心", ["Shopee"]), [], [("虾皮中国", ["Shopee", "Shopee中国", "Sea"])]),
    (("CommBank", []), [], [("Commonwealth Bank", ["CommBank"])]),
], ids=lambda x: x[0] if isinstance(x, tuple) else "")
def test_a_short_name_two_employers_share_does_not_put_the_other_on_the_list(hunt, mine, other, arms):
    """2026-12-29, on a real list: 22 employers showed as added for a shared short name (Power and Water Corporation
    as PwC). The company's arms abroad stay on the list."""
    c = hunt.add_company({"name": mine[0], "aliases": mine[1]})
    m = directory.Matcher(hunt.companies())
    rec = lambda n, a: dict(zip(FIELDS, row(name=n, aliases=a)))  # noqa: E731
    assert [n for n, a in other if m.find(rec(n, a))] == []
    assert [n for n, a in arms if (m.find(rec(n, a)) or {}).get("id") != c["id"]] == []


def test_the_right_company_is_found_when_two_share_a_name_and_the_other_can_be_added(hunt):
    """The row's own company wins over one added earlier that merely shares the name; an employer named as another
    company is also known (Metro) is asked about, then added, never refused as already on the list."""
    fin = hunt.add_company({"name": "Metro Finance", "aliases": ["Metro"]})
    rec = dict(zip(FIELDS, row(name="Metro", full_name="METRO AG", aliases=["Metro Cash & Carry"])))
    with pytest.raises(SameCompany) as e:
        directory.add(hunt, rec)
    assert e.value.same is None and [c["id"] for c in e.value.close] == [fin["id"]]
    ag = directory.add(hunt, rec, different=True)
    assert ag["id"] != fin["id"] and directory.Matcher(hunt.companies()).find(rec)["id"] == ag["id"]
    with pytest.raises(SameCompany) as e:
        directory.add(hunt, rec, different=True)   # on the list by its own name now: never twice
    assert e.value.same["id"] == ag["id"]


def test_search_counts_the_ones_on_the_list_and_leaves_them_out_on_demand(tmp_path, hunt):
    write_copy(tmp_path / "b", "2026-11-20", {"au": [CBA, APS, MARSH], "cn": [CATL]})
    d = Directory(None, bundled=tmp_path / "b")
    assert d.search()["added"] is None                                 # no list given: nothing counted
    hunt.add_company({"name": "CommBank"})
    hunt.add_company({"name": "福建宁德时代新能源科技有限公司"})        # the registered name, another place and form
    m = directory.Matcher(hunt.companies())
    got = d.search(mine=m)
    assert got["total"] == 4 and got["added"] == 2
    left = d.search(mine=m, unadded=True)
    assert left["total"] == 2 and left["added"] == 2 and {r["name"] for r in left["rows"]} == {"Treasury", "Marsh Australia"}
    assert left["natures"] == {"government": 1, "": 1}                 # the filters offer what is left
    assert d.search(mine=m, country="au")["added"] == 1                # counted among what the filters leave


def test_the_same_company_takes_the_rows_names_once_and_says_when_it_has_no_room(hunt):
    c = hunt.add_company({"name": "宁德时代新能源", "aliases": ["CATL"]})
    rec = dict(zip(FIELDS, CATL))
    got = directory.same(hunt, rec, c["id"])
    assert got["aliases"] == ["CATL", "宁德时代", "宁德时代新能源科技股份有限公司"]   # the row's own name first, none twice
    assert directory.Matcher(hunt.companies()).find(rec)["id"] == c["id"]
    assert directory.same(hunt, rec, c["id"])["aliases"] == got["aliases"]       # again: nothing changes
    full = hunt.add_company({"name": "某集团", "aliases": [f"别名{i}" for i in range(12)]})
    with pytest.raises(ValueError, match="12"):
        directory.same(hunt, rec, full["id"])
    assert hunt.company(full["id"])["aliases"] == [f"别名{i}" for i in range(12)]   # no name of theirs is lost


# ---------------------------------------------------------------- finding
def test_search_filters_and_counts(tmp_path):
    write_copy(tmp_path / "b", "2026-11-20", {"au": [CBA, APS, MARSH], "cn": [CATL]})
    d = Directory(None, bundled=tmp_path / "b")
    assert d.search()["total"] == 4
    assert [r["name"] for r in d.search("commbank")["rows"]] == ["Commonwealth Bank"]   # an alias
    assert [r["name"] for r in d.search("canberra")["rows"]] == ["Treasury"]            # a city
    assert [r["name"] for r in d.search("动力")["rows"]] == ["宁德时代"]                  # the line of business
    au = d.search(country="au")
    assert au["total"] == 3 and dict(au["industries"])["insurance"] == 1
    assert au["natures"] == {"private": 1, "government": 1, "": 1}
    assert d.search(country="au", nature="government")["total"] == 1
    assert [r["name"] for r in d.search(careers=True)["rows"]] == ["宁德时代"]
    assert d.search(industry="insurance", country="au")["rows"][0]["name"] == "Marsh Australia"
    page = d.search(limit=2, offset=2)
    assert page["total"] == 4 and len(page["rows"]) == 2
    assert d.search(country="zz")["total"] == 4          # a country not in the directory is no filter
    assert d.matches("CATL")[0]["name"] == "宁德时代" and d.get(d.matches("CATL")[0]["id"])["name"] == "宁德时代"
    with pytest.raises(KeyError):
        d.get("au-99")


def test_the_shipped_copy_is_whole_and_agrees_with_its_index():
    d = Directory(None)
    idx = d.index()
    assert idx["updated"] and {c["code"] for c in idx["countries"]} >= {"cn", "au"}
    for c in idx["countries"]:
        assert len(d.rows(c["code"])) == c["employers"], c["code"]
    assert sum(c["employers"] for c in idx["countries"]) > 8000


# ---------------------------------------------------------------- keeping up to date
def test_a_newer_index_on_github_brings_the_changed_files_into_the_cache(tmp_path):
    bundled = tmp_path / "b"
    write_copy(bundled, "2026-11-20", {"au": [CBA], "cn": [CATL]}, sha=True)
    remote = tmp_path / "r"
    write_copy(remote, "2026-11-25", {"au": [CBA, APS], "cn": [CATL], "sg": [row(name="GIC", nature="sg.state")]}, sha=True)
    fetch = Remote(remote)
    d = Directory(tmp_path / "cache", bundled=bundled, fetch=fetch)
    assert d.search(country="au")["total"] == 1
    r = d.check()
    assert r["updated"] and r["countries"] == ["au", "cn", "sg"]
    assert "cn.json" not in fetch.asked                   # unchanged (same sha256): copied from the bundle, not downloaded
    assert d.index()["updated"] == "2026-11-25"
    assert d.search(country="au")["total"] == 2 and d.search(country="sg")["total"] == 1
    assert d.search(country="cn")["total"] == 1
    # within the day: not asked again; asked again a day later, and the same index changes nothing
    fetch.asked.clear()
    assert d.check() == {"checked": False} and fetch.asked == []
    assert d.check(force=True) == {"checked": True, "updated": False} and fetch.asked == ["index.json"]
    # a new app version ships a newer copy than the cache: the shipped one is read
    write_copy(bundled, "2026-12-01", {"au": [CBA]}, sha=True)
    d2 = Directory(tmp_path / "cache", bundled=bundled, fetch=fetch)
    assert d2.index()["updated"] == "2026-12-01" and d2.search()["total"] == 1


def test_a_copy_built_later_the_same_day_replaces_the_earlier_one(tmp_path):
    """2026-11-20: the shipped copy was made while the Australian list was still being written; the finished one,
    published the same day, said "updated": "2026-11-20" too and looked no newer. The build time decides, and only
    the countries whose sha differs are downloaded."""
    bundled = tmp_path / "b"
    write_copy(bundled, "2026-11-20", {"au": [CBA], "cn": [CATL]})                    # no version: an older index's shape
    remote = tmp_path / "r"
    write_copy(remote, "2026-11-20", {"au": [CBA, APS], "cn": [CATL]}, short=True, version="2026-11-20T10:31:00Z")
    fetch = Remote(remote)
    d = Directory(tmp_path / "cache", bundled=bundled, fetch=fetch)
    r = d.check()
    assert r["updated"] and fetch.asked == ["index.json", "au.json"]                  # cn's sha is the one in hand
    assert d.search(country="au")["total"] == 2 and d.search(country="cn")["total"] == 1
    assert directory.version(d.index()) == "2026-11-20T10:31:00Z"
    # later the same day again: newer by its version alone
    write_copy(remote, "2026-11-20", {"au": [CBA, APS, MARSH], "cn": [CATL]}, short=True, version="2026-11-20T14:02:00Z")
    fetch.asked.clear()
    assert d.check(force=True)["updated"] and fetch.asked == ["index.json", "au.json"]
    assert d.search(country="au")["total"] == 3
    # the same build again changes nothing; an earlier build of the day is never taken for a newer one
    fetch.asked.clear()
    assert d.check(force=True) == {"checked": True, "updated": False} and fetch.asked == ["index.json"]
    write_copy(remote, "2026-11-20", {"au": [CBA]}, short=True, version="2026-11-20T09:00:00Z")
    assert d.check(force=True) == {"checked": True, "updated": False} and d.search(country="au")["total"] == 3
    # a short sha that doesn't match the file: nothing replaced
    write_copy(remote, "2026-11-21", {"au": [CBA], "cn": [CATL]}, short=True, version="2026-11-21T08:00:00Z")
    idx = json.loads((remote / "index.json").read_text(encoding="utf-8"))
    idx["countries"][0]["sha"] = "000000000000"
    (remote / "index.json").write_text(json.dumps(idx), encoding="utf-8")
    assert "sha" in d.check(force=True)["error"] and d.search(country="au")["total"] == 3


def test_an_update_that_fails_is_logged_and_changes_nothing(tmp_path):
    bundled = tmp_path / "b"
    write_copy(bundled, "2026-11-20", {"au": [CBA]}, sha=True)
    # offline
    d = Directory(tmp_path / "c1", bundled=bundled, fetch=Remote(tmp_path, fail=True))
    r = d.check()
    assert "error" in r and "offline" in (tmp_path / "c1" / "directory" / "update.log").read_text(encoding="utf-8")
    assert d.search()["total"] == 1 and not (tmp_path / "c1" / "directory" / "index.json").exists()
    # a file that doesn't match its sha256 (half-written upstream): no index is written, the old copy stays
    remote = tmp_path / "r"
    idx = write_copy(remote, "2026-11-25", {"au": [CBA, APS]}, sha=True)
    (remote / "au.json").write_text(json.dumps({"fields": FIELDS, "rows": [CBA]}), encoding="utf-8")
    d = Directory(tmp_path / "c2", bundled=bundled, fetch=Remote(remote))
    assert "sha" in d.check()["error"] and idx["updated"] != d.index()["updated"]
    assert not (tmp_path / "c2" / "directory" / "index.json").exists()
    # an index in another shape
    (remote / "index.json").write_text("[]", encoding="utf-8")
    d = Directory(tmp_path / "c3", bundled=bundled, fetch=Remote(remote))
    assert "error" in d.check() and d.search()["total"] == 1


def test_the_day_check_never_runs_in_tests_or_twice_a_day(tmp_path, monkeypatch):
    d = Directory(tmp_path / "c", fetch=Remote(tmp_path, fail=True))
    assert d.due()
    (tmp_path / "c" / "directory").mkdir(parents=True)
    (tmp_path / "c" / "directory" / "checked").write_text(str(__import__("time").time()), encoding="utf-8")
    assert not d.due()
    started = []
    monkeypatch.setattr(directory.threading, "Thread", lambda *a, **k: started.append(k) or type("T", (), {"start": lambda s: None})())
    monkeypatch.setenv("STUDIO_DIRECTORY_UPDATE", "on")
    d.check_later()
    assert started == []                                  # checked within the day
    (tmp_path / "c" / "directory" / "checked").unlink()
    monkeypatch.setenv("STUDIO_DIRECTORY_UPDATE", "off")
    d.check_later()
    assert started == []                                  # switched off (the suite)
    monkeypatch.setenv("STUDIO_DIRECTORY_UPDATE", "on")
    d.check_later()
    assert len(started) == 1


# ---------------------------------------------------------------- copying it into the app
def test_the_sync_script_copies_a_checkout_and_refuses_a_broken_one(tmp_path):
    src = tmp_path / "campus-employers"
    write_copy(src / "docs" / "data", "2026-11-20", {"au": [CBA], "sg": [row(name="GIC")]})
    dest = tmp_path / "dest"
    (dest).mkdir()
    (dest / "hk.json").write_text("{}", encoding="utf-8")      # a country no longer listed goes
    run = lambda: subprocess.run([sys.executable, str(ROOT / "scripts" / "sync_directory.py"), "--from", str(src), "--dest", str(dest)],  # noqa: E731
                                 capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    p = run()
    assert p.returncode == 0, p.stderr
    assert sorted(x.name for x in dest.iterdir()) == ["au.json", "index.json", "sg.json"]
    (src / "docs" / "data" / "sg.json").write_text("{\"rows\": 1}", encoding="utf-8")
    p = run()
    assert p.returncode == 1 and "sg.json" in p.stderr
    assert json.loads((dest / "sg.json").read_text(encoding="utf-8"))["rows"]   # nothing was replaced


# ---------------------------------------------------------------- the in-app agent's command (scripts/hunt.py directory)
def test_the_agent_searches_the_directory_and_adds_by_id_or_whole_name(server):
    st, r = server.req("POST", "/api/hunt/do", {"cmd": "directory", "args": {"q": "宁德时代"}})
    assert st == 200 and r["text"] == "found" and r["directory"]["rows"][0]["name"] == "宁德时代"
    assert r["directory"]["rows"][0]["added"] is None
    st, r = server.req("POST", "/api/hunt/do", {"cmd": "directory", "args": {"add": "宁德时代"}, "chat": "c1"})
    assert st == 200 and r["text"] == "added" and r["change"]                # kept, undoable, like add-company
    c = r["company"]["company"]
    assert c["name"] == "宁德时代" and c["nature"] == "cn.private" and c["homepage"]
    st, r = server.req("POST", "/api/hunt/do", {"cmd": "directory", "args": {"q": "宁德时代"}})
    assert r["directory"]["rows"][0]["added"]["id"] == c["id"]
    st, r = server.req("POST", "/api/hunt/do", {"cmd": "directory", "args": {"add": "宁德时代"}})
    assert st == 409 and r["data"]["same"]["id"] == c["id"]                  # already on the list: that one, never twice
    st, r = server.req("POST", "/api/hunt/do", {"cmd": "directory", "args": {"add": "没有这家公司"}})
    assert st == 404 and "search it first" in r["error"]
    # the window's own list
    st, r = server.req("GET", "/api/hunt/directory?country=au&q=commbank")
    assert st == 200 and r["total"] == 1 and r["countries"][0]["name"]
    st, r = server.req("POST", "/api/hunt/directory/add", {"id": r["rows"][0]["id"]})
    assert st == 200 and r["company"]["name"] == "Commonwealth Bank"
    st, r = server.req("POST", "/api/hunt/directory/add", {"id": "au-0"})
    assert st == 409 and r["data"]["same"]


def test_the_window_counts_hides_and_links_the_ones_on_the_list(server):
    # added by hand before the directory was found, under the name the user knows and the registered name
    st, mine = server.req("POST", "/api/hunt/companies", {"name": "宁德时代CATL新能源", "aliases": ["宁德时代新能源科技股份有限公司"]})
    assert st == 200
    from urllib.parse import quote
    st, r = server.req("GET", "/api/hunt/directory?q=" + quote("宁德时代"))
    hit = next(x for x in r["rows"] if x["name"] == "宁德时代")
    assert hit["added"]["id"] == mine["company"]["id"] and r["added"] >= 1                 # its registered name tells it
    st, r = server.req("GET", "/api/hunt/directory?unadded=1&q=" + quote("宁德时代"))
    assert "宁德时代" not in [x["name"] for x in r["rows"]] and all(x["added"] is None for x in r["rows"])
    # a close name: the user says which company it is, and from then on it is on the list
    st, r = server.req("GET", "/api/hunt/directory?q=commbank")
    cba = r["rows"][0]
    st, c = server.req("POST", "/api/hunt/companies", {"name": "Commonwealth"})
    c = c["company"]
    st, r = server.req("POST", "/api/hunt/directory/add", {"id": cba["id"]})
    assert st == 409 and r["data"]["close"][0]["id"] == c["id"]
    st, r = server.req("POST", "/api/hunt/directory/same", {"id": cba["id"], "company": c["id"]})
    assert st == 200 and r["company"]["id"] == c["id"]
    st, r = server.req("GET", "/api/hunt/directory?q=commbank")
    assert r["rows"][0]["added"]["id"] == c["id"]
    st, r = server.req("POST", "/api/hunt/directory/same", {"id": cba["id"], "company": "C9999"})
    assert st == 404


# ---------------------------------------------------------------- logos (2026-12-22)
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8L" + b"\0" * 8


def test_a_rows_logo_is_downloaded_once_and_a_failure_is_not_asked_again_at_once(tmp_path):
    asked = []

    def fetch(url):
        asked.append(url)
        if "bad" in url:
            return b"<html>a login page</html>"
        if "0ff" in url:
            raise OSError("offline")
        return WEBP

    d = Directory(tmp_path / "cache", fetch=fetch)
    p = d.logo("0123456789ab.webp")
    assert p.read_bytes() == WEBP and d.logo("0123456789ab.webp") == p
    assert asked == ["https://raw.githubusercontent.com/RuiquanQiao/campus-employers/main/docs/logos/0123456789ab.webp"]
    for name in ("0ff000000000.webp", "bad000000000.webp"):       # offline; something else than a picture
        assert d.logo(name) is None and d.logo(name) is None
        assert sum(name in u for u in asked) == 1
    for name in ("", "../../companies.json", "x.webp", "0123456789ab.svg"):   # never a path of the caller's making
        assert d.logo(name) is None
    assert len(asked) == 3


def test_a_company_added_from_the_directory_takes_its_rows_logo(server):
    hunt = server.inst.hunt
    folder = hunt.dir.parent / ".cache" / "directory" / "logos"
    st, r = server.req("GET", "/api/hunt/directory?country=au&q=commbank")
    row_ = r["rows"][0]
    assert row_["logo_url"] == f"/api/hunt/directory/logos/{row_['logo']}"
    assert server.req("GET", row_["logo_url"])[0] == 200          # not to be had (tests have no network): empty, no error
    folder.mkdir(parents=True, exist_ok=True)
    (folder / row_["logo"]).write_bytes(WEBP)
    assert server.req("GET", row_["logo_url"])[0] == 200
    st, r = server.req("POST", "/api/hunt/directory/add", {"id": row_["id"]})
    cid = r["company"]["id"]
    end = time.time() + 10
    while time.time() < end and not (hunt.company(cid).get("sources") or {}).get("logo"):
        time.sleep(0.05)
    c = hunt.company(cid)
    assert hunt.logo_path(cid).read_bytes() == WEBP and c["sources"]["logo"] == row_["website"] and c["kept"] == []


def test_a_logo_is_looked_for_on_the_homepage_before_a_hiring_systems_site(server):
    hunt, looked = server.inst.hunt, []
    hunt.find_logo = lambda sites, check: looked.append(sites)
    server.req("POST", "/api/hunt/companies", {"name": "星河科技", "homepage": "https://xinghe.example",
                                               "site": "https://xinghe.zhiye.com/campus"})
    end = time.time() + 10
    while time.time() < end and not looked:
        time.sleep(0.05)
    assert looked == [["https://xinghe.example", "https://xinghe.zhiye.com/campus"]]


def test_a_records_figures_come_with_their_date_and_source():
    """2026-12-22: strength is data. A listed employer's figures arrive dated and sourced; one with none gets none."""
    from jobhunt.directory import facts_of
    rec = dict(zip(FIELDS, CBA))
    f = facts_of(rec)
    assert f["listed"] == "yes" and f["founded"] == 1911 and f["standing"] == ["asx200"]
    assert f["revenue"]["value"] == 28500000000 and f["revenue"]["currency"] == "AUD" and f["revenue"]["as_of"] == "2025-06"
    assert f["revenue"]["source"].startswith("https://") and f["employees"]["source"].startswith("https://")
    assert "listed" not in facts_of(dict(zip(FIELDS, APS)))        # not known is not the same as not listed


def test_an_unlisted_employers_figures_name_their_wikidata_item():
    from jobhunt.directory import facts_of
    f = facts_of({"name": "Yooralla", "facts": {"item": "Q8055234", "period": "2024", "currency": "AUD", "revenue": 146963244, "employees": 1490}})
    assert f["revenue"] == {"value": 146963244, "currency": "AUD", "as_of": "2024", "source": "https://www.wikidata.org/wiki/Q8055234"}
    assert f["employees"]["source"].endswith("/Q8055234")


def test_a_figure_from_a_published_list_keeps_its_own_period_and_page():
    from jobhunt.directory import facts_of
    f = facts_of({"name": "A", "facts": {"item": "Q8055234", "period": "2024", "employees": 1490, "currency": "CNY", "revenue": 5000000000, "valuation": 12000000000, "valuation_currency": "USD",
                                         "funding": "Series D", "src": {"revenue": ["2025", "https://e.com/top500"], "valuation": ["2026-06", "https://e.com/unicorns"], "funding": ["2026", "https://e.com/u"]}}})
    assert f["revenue"] == {"value": 5000000000, "currency": "CNY", "as_of": "2025", "source": "https://e.com/top500"}
    assert f["valuation"] == {"value": 12000000000, "currency": "USD", "as_of": "2026-06", "source": "https://e.com/unicorns"} and f["funding"] == "Series D"
    assert f["employees"]["as_of"] == "2024" and "wikidata" in f["employees"]["source"]


# ---------------------------------------------------------------- how soon it answers (2026-12-30)
def test_a_page_of_the_directory_never_waits_for_todays_market_values(server):
    """A page with a listing not read yet was held for a second and a half: every search was."""
    import threading
    import time
    q = server.inst.hunt.quotes
    asked, go = threading.Event(), threading.Event()

    def slow(url):
        asked.set()
        go.wait(20)
        return "v_sz300750=\"51~宁德时代~300750~400\";".encode("gbk")
    q.off, q.fetch = False, slow
    try:
        server.req("GET", "/api/hunt/directory?country=cn&q=zzz")       # the rows read
        t = time.perf_counter()
        st, r = server.req("GET", "/api/hunt/directory?country=cn&limit=50")
        assert st == 200 and len(r["rows"]) == 50
        # answered with none of the values it held 1.5 s for: they are still being read
        assert time.perf_counter() - t < 1 and asked.wait(5) and not go.is_set()
    finally:
        go.set()
        q.off = True


def test_the_list_is_matched_once_until_it_changes(server, monkeypatch):
    """Each search, filter and "Load more" matched all 40,000 rows to the user's companies anew."""
    made = []
    real = directory.Matcher.__init__
    monkeypatch.setattr(directory.Matcher, "__init__", lambda self, cs: (made.append(1), real(self, cs))[1])
    for q in ("", "q=bank", "country=cn", "country=cn&offset=50"):
        assert server.req("GET", "/api/hunt/directory?" + q)[0] == 200
    assert len(made) == 1
    st, c = server.req("POST", "/api/hunt/companies", {"name": "宁德时代"})
    from urllib.parse import quote
    st, r = server.req("GET", "/api/hunt/directory?q=" + quote("宁德时代"))
    assert next(x for x in r["rows"] if x["name"] == "宁德时代")["added"]["id"] == c["company"]["id"]   # and at once after a change
