"""Autofill: the browser Resume Studio drives (core/browser.py, against tests/fake_sites in a headless
Edge), the profile a resume subset gives a site, the plan between that and what Claude read there, and
the routes plus scripts/browser.py that Claude works through."""
from __future__ import annotations

import functools
import json
import os
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import ROOT, calls

from autofill import profile, sync
from autofill.sites import PRESETS
from core.browser import front_window_of, profile_holder
from core.store import YamlStore

BROWSER_PY = ROOT / "scripts" / "browser.py"
SITES_DIR = Path(__file__).resolve().parent / "fake_sites"
LI = PRESETS["linkedin"]


def load(path: Path):
    return YamlStore(path).load()[0]


# ---- what a resume subset gives a site ----------------------------------------------------
def test_desired_profile_from_a_version(data_file):
    doc = load(data_file)
    all_v = next(v for v in doc["subsets"] if v["id"] == "ALL")
    want = profile.desired(doc, all_v, "en", LI)
    assert want["basics"] == {"headline": "MSc Computer Science student"}
    by_key = {i["key"]: i for i in want["items"]}
    assert by_key["EXP-001"]["section"] == "education"
    assert by_key["EXP-001"]["fields"]["org"] == "Harbour City University"
    assert by_key["EXP-001"]["fields"]["degree"] == "Master of Computer Science"
    assert by_key["EXP-001"]["fields"]["start"] == "2025-02"
    p2e = by_key["EXP-002"]
    assert p2e["section"] == "projects" and p2e["fields"]["end"] == "present"
    # the resume's markup is gone, one line per bullet
    assert p2e["fields"]["description"].splitlines()[1] == \
        "• Built a multi-stage LLM pipeline that turns lecture slides into practice quizzes"
    assert "notes" not in json.dumps(want) and "同组同学写的" not in json.dumps(want, ensure_ascii=False)   # fact layer stays out
    assert want["skills"][:3] == ["Python", "TypeScript", "Java"] and want["skills"].count("Next.js") == 1


def test_desired_follows_the_job_and_the_language(data_file):
    doc = load(data_file)
    job = next(v for v in doc["subsets"] if v["id"] == "RES-TECH-ZH")
    job["entries"] = ["EXP-003", "EXP-001"]
    want = profile.desired(doc, job, "zh", PRESETS["boss"])
    assert [i["key"] for i in want["items"]] == ["EXP-001", "EXP-003"]   # the job's section order: education first
    assert want["items"][0]["fields"]["org"] == "海港城市大学"
    assert want["basics"] == {} and want["skills"] == []                 # BOSS has no headline or skills list


SITE_NOW = {
    "url": "https://www.linkedin.com/in/alex/",
    "basics": {"headline": "Student at HCU", "about": ""},
    "items": [
        {"section": "education", "key": None, "fields": {"org": "The Harbour City University", "degree": "Master of Computer Science",
                                                       "start": "Feb 2025", "end": "Dec 2026",
                                                       "description": "Coursework: Machine Learning, Distributed Systems, Databases, Human-Computer Interaction"}},
        {"section": "projects", "key": None, "fields": {"name": "QuizLoom", "start": "2025-08", "end": "present",
                                                       "description": "Turns papers into exams"}},
        {"section": "projects", "key": None, "fields": {"name": "Old hackathon thing", "start": "2022-03"}},
    ],
    "skills": ["python", "React"],
}


# ---- the local copy and its sync with the site --------------------------------------------
def _p(*items, basics=None, skills=None):
    return {"basics": basics or {}, "skills": skills or [],
            "items": [{"section": s, "fields": f} for s, f in items]}


def test_sync_brings_site_changes_in_and_keeps_mine():
    first = sync.merge(None, None, _p(("experience", {"title": "Intern", "org": "CSIRO", "start": "2024-02", "description": "Flood maps."}),
                                      ("projects", {"name": "P2E", "description": "old"}),
                                      basics={"headline": "Student"}, skills=["Python", "Go"]))
    base, local = first["base"], first["local"]
    assert [i["id"] for i in local["items"]] == ["i1", "i2"] and sync.pending(base, local) == []
    # mine: the headline, P2E's description, a new award, Go off the skills
    local["basics"]["headline"] = "ML engineer"
    local["items"][1]["fields"]["description"] = "new"
    local["items"].append({"id": "i9", "section": "awards", "fields": {"title": "Prize"}})
    local["skills"].remove("Go")
    # the site's: the internship's description, the headline too, a skill, a new project; dates written its own way
    m = sync.merge(base, local, _p(("experience", {"title": "Intern", "org": "CSIRO", "start": "Feb 2024", "description": "Flood risk maps."}),
                                   ("projects", {"name": "P2E", "description": "old"}),
                                   ("projects", {"name": "Plant Disease Classifier", "description": "z"}),
                                   basics={"headline": "Student at HCU"}, skills=["Python", "Go", "Rust"]))
    assert m["conflicts"] == {"basics.headline": {"site": "Student at HCU", "local": "ML engineer"}}
    loc = {i["id"]: i for i in m["local"]["items"]}
    assert loc["i1"]["fields"]["description"] == "Flood risk maps."          # only the site changed it: in
    assert loc["i1"]["fields"]["start"] == "2024-02"                         # the same date written differently: no change
    assert loc["i2"]["fields"]["description"] == "new"                       # only I changed it: mine stays
    assert loc["i3"]["fields"]["name"] == "Plant Disease Classifier" and "i9" in loc          # new on the site: in; my new one stays
    assert m["local"]["skills"] == ["Python", "Rust"] and m["synced"] == 3
    pend = {p["id"]: p for p in sync.pending(m["base"], m["local"])}
    assert set(pend) == {"basics.headline", "item.i2", "item.i9", "skills"}
    assert pend["item.i9"]["op"] == "add" and pend["skills"]["remove"] == ["Go"] and pend["skills"]["add"] == []
    # pushed: the base moves on, the change is no longer pending
    b2 = sync.pushed(m["base"], m["local"], pend["item.i9"])
    assert "item.i9" not in {p["id"] for p in sync.pending(b2, m["local"])}
    # undone: the copy says what the site says again
    assert sync.revert(m["base"], m["local"], "item.i2")["items"][1]["fields"]["description"] == "old"


def test_sync_removals_and_items_added_on_both_sides():
    first = sync.merge(None, None, _p(("projects", {"name": "A", "description": "a"}), ("projects", {"name": "B", "description": "b"})))
    base, local = first["base"], first["local"]
    local["items"] = [i for i in local["items"] if i["fields"]["name"] != "A"]            # I removed A
    local["items"].append({"id": "i7", "section": "projects", "fields": {"name": "C", "description": "c"}})   # and added C
    # the site: B is gone, and C is there now (the user added it there too)
    m = sync.merge(base, local, _p(("projects", {"name": "A", "description": "a"}), ("projects", {"name": "C", "description": "c"})))
    names = [i["fields"]["name"] for i in m["local"]["items"]]
    assert names == ["C"]                                       # B: gone there, untouched here: gone; A: still removed here
    assert [p["op"] for p in sync.pending(m["base"], m["local"])] == ["remove"]   # only A's removal waits
    # gone from the site but edited here: kept, with a note
    first = sync.merge(None, None, _p(("projects", {"name": "A", "description": "a"})))
    first["local"]["items"][0]["fields"]["description"] = "mine"
    m = sync.merge(first["base"], first["local"], _p())
    assert m["local"]["items"][0]["fields"]["description"] == "mine" and m["notes"][0]["kind"] == "removed_there_changed_here"


def test_a_read_covers_only_its_sections():
    first = sync.merge(None, None, _p(("experience", {"title": "Intern", "org": "CSIRO"}), ("projects", {"name": "A"}), basics={"headline": "H"}))
    m = sync.merge(first["base"], first["local"], _p(("projects", {"name": "A"}), ("projects", {"name": "B"})), scope=["projects"])
    assert [i["section"] for i in m["local"]["items"]] == ["experience", "projects", "projects"]   # experience wasn't read: kept
    assert m["local"]["basics"] == {"headline": "H"}


def test_same_school_with_the_degree_worded_differently_is_one_item():
    old = [{"section": "education", "fields": {"org": "Harbour City University", "degree": "Master of Computer Science"}}]
    new = [{"section": "education", "fields": {"org": "The Harbour City University", "degree": "Master's degree, Computer Science"}}]
    assert sync.match(old, new) == {0: 0}   # not "removed one, added another"


def test_current_is_checked():
    _, errs = profile.validate_current({"items": [{"section": "volunteering", "fields": {}},
                                                  {"section": "projects", "fields": {"company": "x"}}],
                                        "basics": {"tagline": "x"}, "skills": "Python"}, LI)
    text = "\n".join(errs)
    assert "items[0].section" in text and "company not known for projects" in text
    assert "basics.tagline" in text and "`skills` must be a list" in text
    _, errs = profile.validate_current({"items": [{"section": "skills", "fields": {}}]}, PRESETS["boss"])
    assert errs   # BOSS has no such section


def test_dates_a_site_can_take():
    assert all(profile.readable_date(s) for s in ("", "2024", "2024-03", "2024年3月", "Mar 2024", "present", "至今"))
    assert not any(profile.readable_date(s) for s in ("2024-13", "2024-00", "明年", "soon"))


def test_signed_out_by_address():
    assert LI.signed_out("https://www.linkedin.com/authwall?trk=x")
    assert LI.signed_out("https://www.linkedin.com/login")
    assert not LI.signed_out("https://www.linkedin.com/in/alex/")
    assert not LI.signed_out("https://example.com/login")
    assert PRESETS["boss"].signed_out("https://www.zhipin.com/web/user/?ka=header-login")


def test_entries_a_site_has_no_section_for_reach_the_window(server):
    """拼多多 (2026-11-30): its online resume was recorded with education and awards only, and the resume's projects
    and internships disappeared from the suggestions without a word. They come back as the reference's "skipped"."""
    st, r = server.req("POST", "/api/autofill/sites", {"name": "Careers", "home": "https://careers.example.com/resume"})
    assert st == 200, r
    sid = r.get("id") or r["site"]["id"]
    now = {"url": "https://careers.example.com/resume", "basics": {"about": ""},
           "items": [i for i in SITE_NOW["items"] if i["section"] == "education"], "skills": [],
           "site": {"sections": ["education", "awards"], "basics": ["about"]}}
    st, r = server.req("POST", f"/api/autofill/{sid}/current", now)
    assert st == 200, r
    ref = server.req("GET", f"/api/autofill/{sid}")[1]["reference"]
    assert ref["skipped"] and all(s["label"] and s["section"] for s in ref["skipped"]), ref["skipped"]
    assert any(s["key"] == "EXP-002" for s in ref["skipped"])    # QuizLoom, a project: said, not dropped


# ---- the routes Claude and the window use ---------------------------------------------------
def test_routes_from_a_read_to_edits_to_report(server, data_file):
    st, r = server.req("GET", "/api/autofill")
    assert st == 200 and [s["id"] for s in r["sites"]] == ["linkedin", "boss"]
    assert r["sites"][0]["changes"] is None and r["browser"]["state"] == "off"
    st, v = server.req("GET", "/api/autofill/linkedin")
    assert v["subset_id"] == "ALL" and v["lang"] == "en" and v["synced"] is False and not v["route"]["recorded"]
    assert server.req("GET", "/api/autofill/boss")[1]["lang"] == "zh"   # the site's usual language when the file has it
    st, v = server.req("PUT", "/api/autofill/linkedin", {"subset_id": "RES-TECH-EN", "lang": "zh"})
    assert st == 200 and v["subset_id"] == "RES-TECH-EN" and v["lang"] == "zh"
    assert server.req("PUT", "/api/autofill/linkedin", {"subset_id": "NOPE"})[0] == 404
    assert server.req("PUT", "/api/autofill/linkedin", {"lang": "fr"})[0] == 400
    server.req("PUT", "/api/autofill/linkedin", {"subset_id": "ALL", "lang": "en"})
    assert server.req("POST", "/api/autofill/linkedin/apply", {})[0] == 409   # nothing read yet
    assert server.req("PUT", "/api/autofill/linkedin/local", {"op": "set", "item": "basics", "field": "headline", "value": "x"})[0] == 400

    # Claude's reading: the first copy of the profile
    st, r = server.req("POST", "/api/autofill/linkedin/current", {"items": [{"section": "pets"}]})
    assert st == 400 and "items[0].section" in r["error"]
    st, r = server.req("POST", "/api/autofill/linkedin/current", SITE_NOW)
    assert st == 200 and "synced." in r["text"] and "projects: QuizLoom" in r["text"]
    v = server.req("GET", "/api/autofill/linkedin")[1]
    assert v["synced"] and v["synced_at"] and v["pending"] == [] and v["local"] == v["base"]
    assert [i["fields"].get("start") for i in v["local"]["items"]] == ["2025-02", "2025-08", "2022-03"]   # dates as YYYY-MM
    assert (data_file.parent / "resume-studio-data" / "autofill" / "linkedin.json").is_file()   # next to the data file
    # the resume, next to the copy: wording it differs in, entries and skills the copy lacks
    ref = v["reference"]
    p2e = next(i for i in v["local"]["items"] if i["fields"].get("name") == "QuizLoom")
    assert ref["items"][p2e["id"]]["key"] == "EXP-002" and "description" in ref["items"][p2e["id"]]["fields"]
    assert any(m["key"] == "EXP-003" for m in ref["missing"]) and "TypeScript" in ref["skills"]
    assert ref["basics"]["headline"] == "MSc Computer Science student"

    # the user's edits: each one a change to push
    def edit(**op):
        st, v = server.req("PUT", "/api/autofill/linkedin/local", op)
        assert st == 200, v
        return v
    edit(op="set", item="basics", field="headline", value="ML engineer in training")
    edit(op="set", item=p2e["id"], field="description", value=ref["items"][p2e["id"]]["fields"]["description"])
    old = next(i for i in v["local"]["items"] if i["fields"].get("name") == "Old hackathon thing")
    edit(op="remove", item=old["id"])
    v = edit(op="add", section="projects", fields=next(m for m in ref["missing"] if m["key"] == "EXP-003")["fields"])
    new_id = v["item"]
    v = edit(op="add_skills", skills=["TypeScript"])
    assert server.req("PUT", "/api/autofill/linkedin/local", {"op": "set", "item": p2e["id"], "field": "company", "value": "x"})[0] == 400
    assert server.req("PUT", "/api/autofill/linkedin/local", {"op": "remove", "item": "nope"})[0] == 404
    ops = {p["id"]: p["op"] for p in v["pending"]}
    assert ops == {"basics.headline": "update", f"item.{p2e['id']}": "update", f"item.{new_id}": "add",
                   f"item.{old['id']}": "remove", "skills": "update"}
    assert all(p["checked"] for p in v["pending"])
    # untick one, undo one
    v = server.req("PUT", "/api/autofill/linkedin", {"ticks": {"skills": False}})[1]
    assert not next(p for p in v["pending"] if p["id"] == "skills")["checked"]
    v = edit(op="revert", change=f"item.{old['id']}")
    assert f"item.{old['id']}" not in {p["id"] for p in v["pending"]}

    # reports from the push: done moves the site's side on
    assert server.req("POST", "/api/autofill/linkedin/report", {"id": "nope", "state": "done"})[0] == 404
    assert server.req("POST", "/api/autofill/linkedin/report", {"id": "basics.headline", "state": "great"})[0] == 400
    assert server.req("POST", "/api/autofill/linkedin/report", {"id": "basics.headline", "state": "done"})[0] == 200
    v = server.req("GET", "/api/autofill/linkedin")[1]
    assert v["base"]["basics"]["headline"] == "ML engineer in training"
    assert "basics.headline" not in {p["id"] for p in v["pending"]}
    assert server.req("GET", "/api/autofill/nowhere")[0] == 404

    # the site changed the same field meanwhile: a conflict, and pushing waits for it
    now = json.loads(json.dumps(SITE_NOW))
    now["basics"]["headline"] = "ML engineer in training"
    now["items"][1]["fields"]["description"] = "Turns lecture slides into quizzes"
    server.req("POST", "/api/autofill/linkedin/current", now)
    v = server.req("GET", "/api/autofill/linkedin")[1]
    key = f"{p2e['id']}.description"
    assert list(v["conflicts"]) == [key] and v["conflicts"][key]["site"] == "Turns lecture slides into quizzes"
    st, r = server.req("POST", "/api/autofill/linkedin/apply", {})
    assert st == 409 and "冲突" in r["error"]
    # the field's own text saved again (a save that came late, after the site's change): no answer to the conflict,
    # which used to vanish from under the user (CI, 2026-12-02)
    v = edit(op="set", item=p2e["id"], field="description", value=v["conflicts"][key]["local"])
    assert list(v["conflicts"]) == [key]
    v = edit(op="settle", key=key, take="site")
    assert v["conflicts"] == {} and f"item.{p2e['id']}" not in {p["id"] for p in v["pending"]}


def test_over_the_limit_blocks_apply(server):
    server.req("POST", "/api/autofill/linkedin/current", SITE_NOW)
    server.req("PUT", "/api/autofill/linkedin/local", {"op": "set", "item": "basics", "field": "about", "value": "y" * 3000})
    v = server.req("GET", "/api/autofill/linkedin")[1]
    about = next(p for p in v["pending"] if p["id"] == "basics.about")
    assert about["fields"][0]["limit"] == 2600 and about["fields"][0]["over"]
    st, r = server.req("POST", "/api/autofill/linkedin/apply", {})
    assert st == 409 and "about" in r["error"]


def test_the_user_picks_the_sites(server, data_file):
    st, r = server.req("GET", "/api/autofill")
    assert [p["id"] for p in r["presets"]] == ["linkedin", "boss"] and all(p["added"] for p in r["presets"])
    server.req("POST", "/api/autofill/linkedin/current", SITE_NOW)

    # off the list, and back with what was read there
    st, r = server.req("DELETE", "/api/autofill/linkedin")
    assert st == 200 and [s["id"] for s in r["sites"]] == ["boss"] and not r["presets"][0]["added"]
    assert server.req("GET", "/api/autofill/linkedin")[0] == 404
    st, r = server.req("POST", "/api/autofill/sites", {"preset": "linkedin"})
    assert st == 200 and r["site"]["id"] == "linkedin" and [s["id"] for s in r["sites"]] == ["boss", "linkedin"]
    assert server.req("GET", "/api/autofill/linkedin")[1]["synced"]

    # any other site, by its address: every section until a read says what it has
    assert server.req("POST", "/api/autofill/sites", {"name": "x", "home": "not an address"})[0] == 400
    assert server.req("POST", "/api/autofill/sites", {"home": "https://a.com", "lang": "fr"})[0] == 400
    st, r = server.req("POST", "/api/autofill/sites", {"name": "SEEK", "home": "www.seek.com.au/profile/me", "lang": "en",
                                                       "notes": "My profile is under Profile → Career history."})
    seek = r["site"]
    assert seek["id"] == "seek" and seek["home"] == "https://www.seek.com.au/profile/me" and not seek["preset"]
    assert seek["sections"] == ["experience", "education", "projects", "awards", "skills"] and not seek["learned"]
    v = server.req("GET", "/api/autofill/seek")[1]
    assert v["lang"] == "en" and v["synced"] is False
    # a second site on the same domain gets an id of its own
    assert server.req("POST", "/api/autofill/sites", {"name": "SEEK 2", "home": "https://seek.com.au"})[1]["site"]["id"] == "seek-2"
    server.req("DELETE", "/api/autofill/seek-2")

    # the first read has to say what the site has; the copy then fits it
    now = {"url": "https://www.seek.com.au/profile/me", "basics": {"about": ""},
           "items": [{"section": "experience", "key": None, "fields": {"title": "Tutor", "org": "HCU", "start": "2026-02"}}]}
    st, r = server.req("POST", "/api/autofill/seek/current", now)
    assert st == 400 and "`site`" in r["error"]
    st, r = server.req("POST", "/api/autofill/seek/current", {**now, "site": {"sections": ["experience", "pets"]}})
    assert st == 400 and "site.sections" in r["error"]
    st, r = server.req("POST", "/api/autofill/seek/current", {**now, "site": {
        "sections": ["experience", "education", "skills"], "basics": ["about"], "limits": {"basics.about": 500},
        "lacks": {"experience": ["location"]}}})
    assert st == 200, r
    v = server.req("GET", "/api/autofill/seek")[1]
    assert v["site"]["learned"] and v["site"]["sections"] == ["experience", "education", "skills"]
    assert v["site"]["fields"]["experience"] == ["title", "org", "start", "end", "description"]
    assert v["site"]["limits"] == {"basics.about": 500} and v["local"]["items"][0]["fields"]["title"] == "Tutor"
    # later reads may leave `site` out
    assert server.req("POST", "/api/autofill/seek/current", now)[0] == 200

    # the user changes any site; an empty field goes back to the preset's own
    st, r = server.req("PUT", "/api/autofill/linkedin/settings", {"name": "LinkedIn (work)", "notes": "Skip the Featured card.", "index": 0})
    assert st == 200 and [s["id"] for s in r["sites"]] == ["linkedin", "boss", "seek"] and r["sites"][0]["name"] == "LinkedIn (work)"
    assert server.req("PUT", "/api/autofill/seek/settings", {"home": ""})[0] == 400   # a site of one's own needs its address
    server.req("PUT", "/api/autofill/linkedin/settings", {"name": ""})
    assert server.req("GET", "/api/autofill")[1]["sites"][0]["name"] == "LinkedIn"
    saved = json.loads((data_file.parent / "resume-studio-data" / "autofill" / "sites.json").read_text(encoding="utf-8"))
    assert [s["id"] for s in saved["sites"]] == ["linkedin", "boss", "seek"] and "name" not in saved["sites"][0]

    # what Claude is told: the user's notes, and (for a site of their own) to say what it has
    from autofill import prompts
    from autofill.service import Autofill
    from resume.service import Studio
    a = Autofill(Studio(data_file))
    li = a.site("linkedin")
    assert "Skip the Featured card." in prompts.learn_context(li, "d.yaml", None, "", False)
    assert "new to Resume Studio" not in prompts.learn_context(li, "d.yaml", None, "", False)
    ctx = prompts.learn_context(a.site("seek"), "d.yaml", None, "", True)
    assert "Profile → Career history." in ctx and '"site":' in ctx and "Last time it had" in ctx

    # every site can go, presets too: the page then asks which to add
    for sid in ("linkedin", "boss", "seek"):
        server.req("DELETE", "/api/autofill/" + sid)
    assert server.req("GET", "/api/autofill")[1]["sites"] == []


def test_a_companys_careers_site_keeps_a_copy_like_a_platform(server, data_file):
    """A company's 网申 profile is a site of kind "company" (docs/JOB_HUNT.md step 4): its name and address are the
    company's, it is compared with the company's subset, it isn't one of the Platforms, and a site on a recruiting
    system starts with what was learned on another company's site on that system."""
    def company(name, site="", subset="", system=""):
        c = server.req("POST", "/api/hunt/companies", {"name": name, **({"site": site} if site else {}), **({"subset": subset} if subset else {})})[1]["company"]
        if system:
            server.req("PUT", f"/api/hunt/companies/{c['id']}", {"sites": [{"url": c["site"], "kind": "campus", "system": system}]})
        return c["id"]
    a = company("星河科技", "https://xinghe.example.com/campus", "RES-TECH-EN", "北森")
    b = company("云帆科技", "https://yunfan.example.com/campus", system="北森")
    bare = company("无站点公司")

    assert server.req("POST", "/api/autofill/sites", {"company": "C999"})[0] == 404
    st, r = server.req("POST", "/api/autofill/sites", {"company": bare})
    assert st == 400 and r["error"]   # no sign-up address yet: said, never a site with no address
    st, r = server.req("POST", "/api/autofill/sites", {"company": a})
    assert st == 200, r
    s = r["site"]
    assert s["kind"] == "company" and s["company"] == a and s["name"] == "星河科技" and s["home"] == "https://xinghe.example.com/campus"
    assert s["system"] == "北森" and not s["learned"]
    sid = s["id"]
    # one per company: adding it again is the same site
    assert server.req("POST", "/api/autofill/sites", {"company": a})[1]["site"]["id"] == sid
    # compared with the company's subset, the one "Mark as sent" keeps
    v = server.req("GET", f"/api/autofill/{sid}")[1]
    assert v["subset_id"] == "RES-TECH-EN" and v["site"]["kind"] == "company"
    # the tracker's Platforms are platforms only
    assert [p["id"] for p in server.req("GET", "/api/hunt")[1]["platforms"]] == ["linkedin", "boss"]

    # what the AI is told: whose careers site, what never to press, which system
    from autofill import prompts
    ctx = prompts.learn_context(next(x for x in _fill_of(server).sites() if x.id == sid), "d.yaml", None, "", False)
    assert "星河科技's own careers site" in ctx and "投递" in ctx and "runs on 北森" in ctx and "证件号码" in ctx and "applicant details" in ctx
    # a site with no online resume yet: reading creates the empty one, so the route is recorded on the real editor (立讯精密, 2026-12-17)
    assert "No online resume yet" in ctx and "the one change allowed while reading" in ctx and "`form`" in ctx and "`attachment`" in ctx

    # its first read says what it has; the next company on 北森 starts with that
    now = {"url": "https://xinghe.example.com/campus/resume", "basics": {"about": "热爱编程"},
           "items": [{"section": "education", "key": None, "fields": {"org": "HCU", "degree": "MSc", "start": "2025-07"}}],
           "site": {"sections": ["education", "experience", "projects"], "basics": ["about"], "limits": {"basics.about": 500},
                    "lacks": {"projects": ["link"]}}}
    st, r = server.req("POST", f"/api/autofill/{sid}/current", now)
    assert st == 200, r
    r = server.req("POST", "/api/autofill/sites", {"company": b})[1]
    sb = r["site"]
    assert sb["learned"] and sb["learned_from"] == sid and sb["sections"] == ["education", "experience", "projects"]
    assert sb["limits"] == {"basics.about": 500} and sb["fields"]["projects"] == ["name", "role", "start", "end", "description"]
    assert "Another company's careers site on 北森" in prompts.learn_context(
        next(x for x in _fill_of(server).sites() if x.id == sb["id"]), "d.yaml", None, "", False)

    # the company's name and address are its page's: a change there is the copy's at once; the site's own settings
    # can't change them
    server.req("PUT", f"/api/hunt/companies/{a}", {"name": "星河集团", "site": "https://xinghe.example.com/join"})
    s = next(x for x in server.req("GET", "/api/autofill")[1]["sites"] if x["id"] == sid)
    assert s["name"] == "星河集团" and s["home"] == "https://xinghe.example.com/join"
    server.req("PUT", f"/api/autofill/{sid}/settings", {"name": "x", "home": "https://elsewhere.example.com", "notes": "简历在 个人中心 → 我的简历"})
    s = next(x for x in server.req("GET", "/api/autofill")[1]["sites"] if x["id"] == sid)
    assert s["name"] == "星河集团" and s["home"] == "https://xinghe.example.com/join" and s["notes"].startswith("简历在")

    # off the list and back: what was read and learned there comes back with it
    server.req("DELETE", f"/api/autofill/{sid}")
    assert sid not in [x["id"] for x in server.req("GET", "/api/autofill")[1]["sites"]]
    s = server.req("POST", "/api/autofill/sites", {"company": a})[1]["site"]
    assert s["id"] == sid and s["learned"] and not s["learned_from"] and s["notes"].startswith("简历在")
    assert server.req("GET", f"/api/autofill/{sid}")[1]["synced"]
    # a company that is deleted takes its site off the list
    server.req("DELETE", f"/api/hunt/companies/{b}")
    assert sb["id"] not in [x["id"] for x in server.req("GET", "/api/autofill")[1]["sites"]]


def _fill_of(server):
    """The running app's Autofill (its companies hook is the tracker's)."""
    return server.inst.fill


def run_steps(server, data_file, steps: dict):
    """What fake Claude runs when a message has these words (scripts/browser.py, as Bash)."""
    os.environ["FAKE_CLAUDE_RUN"] = json.dumps(steps)


# Chromium's blocked ports above 1024 (net/base/port_util.cc)
UNSAFE_PORTS = {1719, 1720, 1723, 2049, 3659, 4045, 4190, 5060, 5061, 6000, 6566, 6665, 6666, 6667, 6668, 6669, 6679,
                6697, 10080}


@pytest.fixture
def fake_site():
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(SITES_DIR))
    handler.log_message = lambda *a, **k: None
    while True:   # a random port can be one browsers refuse to open (ERR_UNSAFE_PORT: 6697 IRC, 5060 SIP, …)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        if srv.server_port not in UNSAFE_PORTS:
            break
        srv.server_close()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def headless(monkeypatch):
    monkeypatch.setenv("RESUME_STUDIO_BROWSER_HEADLESS", "1")
    monkeypatch.setenv("RESUME_STUDIO_BROWSER_PACE", "0")
    monkeypatch.setenv("RESUME_STUDIO_BROWSER", "msedge")


@pytest.fixture
def live(headless, server, data_file, fake_site, monkeypatch):
    """The server with a headless browser, and LinkedIn pointed at the fake profile page."""
    import dataclasses
    fake = dataclasses.replace(LI, home=fake_site + "/linkedin/profile.html", domains=["127.0.0.1"])
    monkeypatch.setitem(PRESETS, "linkedin", fake)
    (data_file.parent / "resume-studio-data" / ".cache").mkdir(parents=True, exist_ok=True)
    (data_file.parent / "resume-studio-data" / ".cache" / "server.json").write_text(json.dumps({"url": server.url}), encoding="utf-8")
    server.inst.browser.headless, server.inst.browser.pace = True, 0
    yield server
    os.environ.pop("FAKE_CLAUDE_RUN", None)


def cli(data_file, *args, stdin: str = "", chat: str | None = None) -> subprocess.CompletedProcess:
    """scripts/browser.py as a chat runs it (`chat`: the chat's id, which the app puts in its environment)."""
    env = {k: v for k, v in os.environ.items() if k != "RESUME_STUDIO_CHAT"}
    if chat:
        env["RESUME_STUDIO_CHAT"] = chat
    return subprocess.run([sys.executable, str(BROWSER_PY), "--data", str(data_file), *args], input=stdin.encode("utf-8"),
                          capture_output=True, timeout=120, env=env)


def out(p) -> str:
    return (p.stdout + p.stderr).decode("utf-8", errors="replace")


def ref_of(text: str, needle: str) -> str:
    line = next(l for l in text.splitlines() if needle in l)
    return line.split("]")[0].strip(" [")


def test_a_posting_is_read_in_a_tab_of_its_own(live, data_file, fake_site):
    """jobhunt/reader.py on a page drawn by its script after loading: its JD, where and until when; the tab the
    user (or Claude) works in is left where it was, and the reading tab is gone afterwards."""
    from jobhunt.reader import read_posting
    b = live.inst.browser
    b.open(fake_site + "/linkedin/profile.html")
    got = read_posting(b, fake_site + "/jobs/posting.html")
    assert got["jd"].startswith("岗位职责") and "任职要求" in got["jd"] and got["jd"].rstrip().endswith("项目经验者优先。")
    assert "立即投递" not in got["jd"] and "首页" not in got["jd"] and "工作地点" not in got["jd"]
    assert [p["area"] for p in got["places"]] == ["Hangzhou", "Shanghai"] and got["deadline"] == "2026-11-30"
    assert not any("/jobs/posting.html" in x["url"] for x in b.tabs()) and b.here()["url"].endswith("/linkedin/profile.html")
    assert live.req("GET", "/api/browser")[1]["url"].endswith("/linkedin/profile.html")


def test_scripts_for_one_address_share_one_opened_page(live):
    """长鑫's route has 17 pages on one address: opened once, not 17 times, each opening a chance for a slow
    network to time out. A script that leaves the address gets the page opened again for the next one; a script
    that fails is that script's trouble alone; a page that doesn't open in time says so."""
    from core.browser import PageNotOpened
    gets: list[str] = []

    class Site(SimpleHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/favicon.ico":   # the browser asks for it on its own
                gets.append(self.path)
            if self.path == "/slow":
                time.sleep(4)   # the far side of the world: no answer before the 1 s the test allows
            body = b"<html><body><h1>jobs</h1></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    b = live.inst.browser
    try:
        got = b.read_pages(base + "/jobs", ["async (h) => 1", "async (h) => { throw new Error('no list'); }", "async (h) => 3"])
        assert gets == ["/jobs"] and got[0] == 1 and got[2] == 3 and "no list" in str(got[1])
        # the first script went elsewhere on the site: the second starts from the address again
        gets.clear()
        got = b.read_pages(base + "/jobs", ["async (h) => { location.href = '/other'; await new Promise(() => {}); }",
                                            "async (h) => location.pathname"], timeout=3)
        assert got[1] == "/jobs" and gets.count("/jobs") == 2
        got = b.read_pages(base + "/slow", ["async (h) => 1", "async (h) => 2"], open_timeout=1)
        assert all(isinstance(x, PageNotOpened) for x in got) and "timed out" in str(got[0])
        assert not any(base in t["url"] for t in b.tabs())   # the reading tabs are gone
    finally:
        srv.shutdown()


def test_a_browser_work_started_closes_itself_when_the_work_is_done(live, fake_site):
    """A browser a scan, a check or Claude started closes once nothing uses it; one the user opened stays."""
    b = live.inst.browser
    busy = {"on": False}
    b.busy = lambda: busy["on"]
    try:
        b.stop()
        assert b.ensure() is True and b.ensure() is False          # the first call started it; the second found it running
        assert b.status()["owner"] == "work"
        with b.hold():                                             # a scan reading: never closed under it
            b.read_page(fake_site + "/jobs/posting.html", "async (h) => 1")
            assert not b.close_if_idle(after=0)
        assert b.close_if_idle(after=0) and b.status()["state"] == "off"
        # Claude opened a page during a reply: it stays while a chat replies, and closes after (the page was Claude's)
        b.open(fake_site + "/linkedin/profile.html")
        busy["on"] = True
        assert not b.close_if_idle(after=0) and b.status()["state"] == "running"
        busy["on"] = False
        # the browser's own watcher asks every 2 s with `idle_close`: the same 30 s here, or it sets "closing" back
        # between the call and the read (2026-11-30: every run, once publishing the status had slowed down)
        b.idle_close = 30
        assert not b.close_if_idle(after=30) and not b.status()["closing"]   # the wait counts from the end of the reply
        b.last_used -= 20                                          # the last seconds: the window may keep it open
        assert not b.close_if_idle(after=30) and b.status()["closing"]
        assert live.req("POST", "/api/browser/keep", {})[1]["owner"] == "user"
        assert not b.close_if_idle(after=0) and not b.status()["closing"] and b.status()["state"] == "running"
        b.stop()
        b.open(fake_site + "/linkedin/profile.html")
        assert b.close_if_idle(after=0) and b.status()["state"] == "off"
        # the user opened it (or Claude showed it to them): it stays until they close it
        code, st = live.req("POST", "/api/browser/start", {})   # right after a close: it waits for that one to let go
        assert code == 200, st
        assert b.status()["owner"] == "user" and not b.close_if_idle(after=0) and b.status()["state"] == "running"
        # and it closes by itself, with no one calling: the watcher started with it
        b.stop()
        b.idle_close = 0.4
        b.ensure()
        deadline = time.time() + 15
        while b.status()["state"] != "off" and time.time() < deadline:
            time.sleep(0.2)
        assert b.status()["state"] == "off"
    finally:
        b.idle_close = 60
        b.busy = lambda: bool(live.inst.chats.running())


def test_work_runs_the_browser_with_no_window_and_pages_see_a_windowed_one(tmp_path, fake_site, monkeypatch):
    """Reading (a scan, Claude's open/snapshot) starts the browser windowless, with no test switch on: nothing shows
    beside the screen or flashes in the taskbar (2026-11-09). Pages still see the user agent of a windowed browser."""
    from core.browser import ManagedBrowser
    monkeypatch.setenv("RESUME_STUDIO_BROWSER", "msedge")
    b = ManagedBrowser(tmp_path / "profiles", tmp_path / "browser.log", pace=0)   # headless=False: production's
    try:
        assert b.ensure() is True and b.status()["shown"] is False
        assert "HeadlessChrome" in b.conn.send("Browser.getVersion")["userAgent"]
        b.open(fake_site + "/linkedin/profile.html")
        ua = b._eval_page("navigator.userAgent")
        brands = b._eval_page("JSON.stringify(navigator.userAgentData ? navigator.userAgentData.brands : [])")
        assert "Headless" not in ua and "Edg" in ua
        assert "Headless" not in brands and "Microsoft Edge" in brands
        assert b.read_page(fake_site + "/jobs/posting.html", "async (h) => document.title")   # a scan's read
        assert b.status()["shown"] is False
    finally:
        b.stop()


def test_a_posting_is_read_in_a_windowless_browser_while_the_browser_has_a_window(tmp_path, fake_site, monkeypatch):
    """With the browser's window open (the AI recording a route), reading a posting opened a window of its own that
    showed about:blank, then the posting, before it was moved away, in the taskbar too (2026-12-17). It is read by a
    second browser with no window, and nothing opens in the first. That one never gets the user's cookies: given
    them, it signed the user out of 立讯精密 at every click (recruiting systems renew the session token at each
    visit). A posting it sees nothing on is read in the first, as before."""
    from core.browser import ManagedBrowser
    monkeypatch.setenv("RESUME_STUDIO_BROWSER", "msedge")
    b = ManagedBrowser(tmp_path / "profiles", tmp_path / "browser.log", pace=0)
    try:
        b.ensure()
        b.shown = True   # as with a window (the tests' browsers never get one)
        b.conn.send("Storage.setCookies", {"cookies": [{"name": "sid", "value": "signed-in", "domain": "127.0.0.1", "path": "/"}]})
        opened = []
        b.conn.listeners.append(lambda m: opened.append(m) if m.get("method") == "Target.targetCreated" and m["params"]["targetInfo"]["type"] == "page" else None)
        page = fake_site + "/jobs/posting.html"
        assert b.read_page(page, "async (h) => 'seen:' + document.cookie", unseen=True) == "seen:"   # a visitor's look
        assert not opened, opened                      # no tab, no window in the browser the user sees
        assert b._bg is not None and b._bg.state == "running" and b._bg.status()["shown"] is False
        assert b.run_signed_out(page, "async (h) => document.cookie") == ""
        assert not opened, opened
        # nothing for a visitor: read signed in, here
        assert b.read_page(page, "async (h) => document.cookie", unseen=True, enough=bool) == "sid=signed-in"
        assert not [c for c in b._bg.conn.send("Storage.getCookies", {})["cookies"] if c["name"] == "sid"]   # never given the user's sign-in
        assert b.read_page(page, "async (h) => 1") == 1 and len(opened) == 2   # any other read: here, as before
    finally:
        b.stop()
    assert b._bg.state != "running"                    # closed with it


def test_showing_the_browser_reopens_it_with_a_window_and_keeps_each_works_page(live, fake_site):
    """`front` (the 显示浏览器 button, a sign-in, a form filled for the user) opens the windowless browser anew with a
    window; each chat finds its page again in its own tab. (The tests' browser stays headless, flagged shown.)"""
    b = live.inst.browser
    b.stop()
    with b.acting("chat-a"):
        b.open(fake_site + "/linkedin/profile.html")
    with b.acting("chat-b"):
        b.open(fake_site + "/jobs/posting.html")
    assert b.status()["shown"] is False and b.status()["owner"] == "work"
    first = b.conn
    assert live.req("POST", "/api/browser/start", {})[1]["shown"] is True
    assert b.conn is not first and b.status()["owner"] == "user"
    with b.acting("chat-a"):
        assert b.here()["url"].endswith("/linkedin/profile.html")
    with b.acting("chat-b"):
        assert b.here()["url"].endswith("/jobs/posting.html")
    assert b.tab_of["chat-a"] != b.tab_of["chat-b"]
    second = b.conn
    b.front()                                                     # shown already: nothing reopens
    assert b.conn is second
    b.stop()
    assert b.status()["shown"] is False


def test_a_chat_never_takes_the_page_the_user_is_reading(live, fake_site):
    """User, 2026-11-30: with Resume Studio's browser shown and a careers page open in it, a chat's `open` navigated
    that same tab away. A chat now opens a tab of its own, and the user's page stays as it was."""
    b = live.inst.browser
    b.stop()
    assert live.req("POST", "/api/browser/start", {})[1]["shown"] is True
    b.open(fake_site + "/linkedin/profile.html")                  # the window's own tab: what the user reads
    mine = b.tab_of[None]
    with b.acting("chat-c"):
        b.open(fake_site + "/jobs/posting.html")
        assert b.current != mine
    with b.acting(None):
        assert b.here()["url"].endswith("/linkedin/profile.html")
    assert b.pages[mine]["url"].endswith("/linkedin/profile.html")
    b.stop()


def test_browser_command_drives_a_real_page(live, data_file, fake_site):
    """scripts/browser.py → the window → CDP → a headless Edge with its own profile."""
    r = cli(data_file, "open", fake_site + "/linkedin/profile.html")
    assert r.returncode == 0, out(r)
    assert "ok: Alex Chen | Profile" in out(r)
    snap = out(cli(data_file, "snapshot"))
    # the whole document, also below the fold
    assert "## Education" in snap and "Harbour City University" in snap and "[1] button \"Edit intro\"" in snap
    r = cli(data_file, "click", ref_of(snap, '"Edit intro"'))
    assert r.returncode == 0, out(r)
    assert 'target: button "Edit intro"' in out(r)   # what the chat shows as the step
    dlg = out(cli(data_file, "snapshot", "--dialog"))
    assert dlg.splitlines()[1].startswith("=== dialog \"Edit intro\"") and "maxlength=220" in dlg
    r = cli(data_file, "type", ref_of(dlg, '"Headline*"'), "--stdin", stdin="AI Agent Engineer · 大模型工具")
    assert 'the field now holds: "AI Agent Engineer · 大模型工具"' in out(r)
    cli(data_file, "click", ref_of(dlg, 'button "Save"'))
    snap = out(cli(data_file, "snapshot"))
    assert "AI Agent Engineer · 大模型工具" in snap.splitlines()[2]
    # what the page's own script holds came from trusted input events
    page = live.inst.browser._eval_page("JSON.stringify({h: DB.headline, untrusted: !!state.untrusted})")
    assert json.loads(page) == {"h": "AI Agent Engineer · 大模型工具", "untrusted": False}
    shot = out(cli(data_file, "screenshot"))
    path = shot.split("saved: ")[1].strip()
    assert Path(path).is_file() and Path(path).is_relative_to(data_file.parent / "resume-studio-data" / ".cache" / "browser")
    assert "only files in" in out(cli(data_file, "upload", "1", str(ROOT / "README.md")))
    assert "not a text field" in out(cli(data_file, "type", "1", "--text", "x"))
    assert "is not on the page" in out(cli(data_file, "click", "999"))
    # buttons that show only while the mouse is over their row (BOSS直聘's 编辑 / 删除) are listed, and click reaches them
    edit = next(l for l in snap.splitlines() if "编辑" in l)
    assert "(shows on hover)" in edit and "删除" in snap
    r = cli(data_file, "click", ref_of(snap, '"编辑"'))
    assert r.returncode == 0 and 'target: link "编辑"' in out(r), out(r)
    assert live.inst.browser._eval_page("document.getElementById('edu-edit').textContent") == "编辑 ✓"
    assert cli(data_file, "hover", ref_of(snap, '"Edit intro"')).returncode == 0
    assert cli(data_file, "press", "Escape").returncode == 0
    # its own profile, inside the app's folder (never the user's everyday browser profile)
    prof = data_file.parent / "local" / "browser" / "msedge"
    assert (prof / "DevToolsActivePort").is_file()
    st, b = live.req("GET", "/api/browser")
    assert b["state"] == "running" and b["browser"] == "Microsoft Edge" and b["url"].endswith("/linkedin/profile.html")
    live.req("POST", "/api/browser/stop", {})
    assert live.req("GET", "/api/browser")[1]["state"] == "off"


def test_typing_leaves_the_field_so_a_site_saving_on_blur_keeps_the_text(live, data_file, fake_site):
    """立讯精密's hotjob page, 2026-12-17: 项目描述 takes its text into what the site saves only when the field is left.
    `type` used to leave the focus in the box, so the box showed the text, the autosave sent the old copy, and the
    description was empty after every reload. Typing now leaves the field; `--stay` keeps it for a suggestion box."""
    cli(data_file, "open", fake_site + "/editor/blur-save.html")
    snap = out(cli(data_file, "snapshot"))
    desc = "• 开发 paper2exam.com，将学术论文转为练习\n• 多阶段 LLM 流水线"
    r = cli(data_file, "type", ref_of(snap, 'textbox "项目描述"'), "--stdin", stdin=desc)
    assert r.returncode == 0, out(r)
    b = live.inst.browser
    assert json.loads(b._eval_page("JSON.stringify(DB)"))["desc"] == desc
    assert b._eval_page("document.activeElement === document.body") is True
    # a box whose suggestions are picked next keeps the focus, and its list stays open
    r = cli(data_file, "type", ref_of(snap, 'textbox "城市"'), "--text", "杭", "--stay")
    assert r.returncode == 0, out(r)
    assert b._eval_page("document.activeElement.id") == "city"
    assert b._eval_page("document.getElementById('suggest').hidden") is False


def test_a_hidden_file_field_is_listed_and_a_sensitive_answer_is_typed_unseen(live, data_file, fake_site):
    """立讯精密, 2026-12-17: the 上传简历 button hides its real file field, so the snapshot showed only the button and the
    AI said nothing could be uploaded. The hidden field is listed and `upload` fills it. And 证件号码: typed from the
    user's applicant details by Resume Studio itself, never in anything the AI reads."""
    cli(data_file, "open", fake_site + "/editor/upload.html")
    snap = out(cli(data_file, "snapshot"))
    assert "file" in snap and "hidden: `upload`" in snap, snap
    pdf = data_file.parent / "exports" / "cv.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    ref = next(line.split("]")[0].strip(" [") for line in snap.splitlines() if "hidden: `upload`" in line)
    r = cli(data_file, "upload", ref, str(pdf))
    assert r.returncode == 0, out(r)
    b = live.inst.browser
    assert json.loads(b._eval_page("JSON.stringify(DB)"))["file"] == "cv.pdf"

    secret = "320102200001011234"
    assert live.req("PUT", "/api/facts/id_number", {"value": secret})[0] == 200
    idref = ref_of(snap, 'textbox "证件号码"')
    r = cli(data_file, "type", idref, "--fact", "证件号码")
    assert r.returncode == 0, out(r)
    assert b._eval_page("document.getElementById('idno').value") == secret
    assert secret not in out(r)
    later = out(cli(data_file, "snapshot"))
    assert secret not in later and "[hidden: ID number]" in later, later
    facts = out(cli(data_file, "facts"))
    assert secret not in facts and "ID number" in facts
    # a site's bare wording is never a field: a fact about the user gets a clear name of its own, then its answer
    assert "no field" in out(cli(data_file, "fact", "班级排名", "--value", "前10%"))
    assert "added" in out(cli(data_file, "fact", "本科班级排名", "--new", "--group", "education"))
    r = cli(data_file, "fact", "本科班级排名", "--value", "前10%")
    assert r.returncode == 0 and "前10%" in out(r), out(r)
    assert "本科班级排名" in out(cli(data_file, "facts"))
    assert "sensitive" in out(cli(data_file, "fact", "家庭住址", "--value", "某路 1 号"))   # never through the AI


def test_a_page_busy_for_longer_than_a_command_waits_still_answers(live, data_file, fake_site):
    """BOSS直聘's home page keeps its main thread busy for seconds at a time while it loads; a command
    sent meanwhile waits for the page instead of timing out (the push used to fail on every item)."""
    cli(data_file, "open", fake_site + "/jobs/busy.html")
    snap = out(cli(data_file, "snapshot"))
    r = cli(data_file, "click", ref_of(snap, '"Get busy"'))
    assert r.returncode == 0, out(r)
    time.sleep(0.5)                                  # its script now runs for 33 s; CDP calls give up after 30
    r = cli(data_file, "snapshot")
    assert r.returncode == 0 and "done" in out(r), out(r)


def test_a_page_drawn_after_load_is_read_not_given_up_on(live, data_file, fake_site):
    """campus.nio.com is "complete" with an empty body and draws itself a second later: Codex took the empty
    snapshot it got right after `open` for "can't be read" and stopped. open and snapshot wait until the page
    shows something; a page that never does says so, and how to go on, instead of printing only its title."""
    r = cli(data_file, "open", fake_site + "/jobs/late.html")
    assert r.returncode == 0 and "note:" not in out(r), out(r)
    snap = out(cli(data_file, "snapshot"))
    assert "# Campus hiring" in snap and 'link "Apply now"' in snap, snap
    # snapshot alone waits too (the page opened by a click, or reloaded)
    live.inst.browser._eval_page("location.reload()")
    snap = out(cli(data_file, "snapshot"))
    assert 'link "Apply now"' in snap, snap
    r = cli(data_file, "open", fake_site + "/jobs/blank.html")
    assert "note: the page shows nothing yet" in out(r), out(r)
    snap = out(cli(data_file, "snapshot"))
    assert "the page shows nothing yet" in snap and "not unreadable" in snap, snap
    assert "the page shows nothing yet" in out(cli(data_file, "text"))


def test_a_slow_read_never_holds_up_another_chat(live, data_file, fake_site):
    """2026-11-04: the daily scan read a slow site and held the one browser lock for minutes; every chat's `open`
    and `snapshot` queued behind it, timed out after 3 minutes and the AI gave up on sites that read fine. Each
    piece of work now holds only its own lock: a chat drives its tab while a scan reads in another."""
    b = live.inst.browser
    b.open(fake_site + "/linkedin/profile.html")                 # the browser is up
    slow = "async (h) => { await h.sleep(12000); return {done: true}; }"
    got = {}
    reader = threading.Thread(target=lambda: got.update(r=b.read_page(fake_site + "/jobs/slow.html", slow, timeout=60)))
    reader.start()
    time.sleep(1.5)                                             # the scan is reading now, its 12 s script running
    r = cli(data_file, "open", fake_site + "/jobs/late.html", chat="chat-a")
    snap = out(cli(data_file, "snapshot", chat="chat-a"))
    assert r.returncode == 0 and 'link "Apply now"' in snap, out(r) + snap
    # done while the scan's 12 s read still runs: it never waited behind it. (A limit of 9 s on the chat's two
    # commands said the same by the clock, and a busy machine took 9.1 s to start them, 2026-12-02.)
    assert reader.is_alive(), "the chat waited for the scan's read to end"
    reader.join(30)
    assert got["r"] == {"done": True}
    # waiting it can't avoid (its own earlier command still running) is said as waiting, never as the page's slowness
    long = "async (h) => { await h.sleep(10000); return 1; }"   # long enough that the snapshot's own start-up fits
    first = threading.Thread(target=lambda: cli(data_file, "extract", "--stdin", stdin=long, chat="chat-a"))
    first.start()
    # until its command is in the browser: a fixed second was too short on a busy machine, where starting the
    # command line took longer, so the snapshot ran first and had nothing to wait for (2026-11-10)
    deadline = time.time() + 30
    while not b.acting_now.get("chat-a") and time.time() < deadline:
        time.sleep(0.05)
    r = out(cli(data_file, "snapshot", chat="chat-a"))
    first.join(30)
    assert "first waited" in r and "not this page being slow" in r, r


def test_two_chats_driving_at_once_keep_to_their_own_tabs(live, data_file, fake_site):
    """A scan chat reading a careers site while another chat pushes a profile (2026-10-30: the scan's `open` took
    the tab the push was clicking in, and the push's next snapshot landed on the careers page). Each chat works in
    a tab of its own, chosen by the chat id scripts/browser.py sends; so does a check for updates."""
    b = live.inst.browser
    profile_url, posting_url = fake_site + "/linkedin/profile.html", fake_site + "/jobs/posting.html"

    def drive(chat: str, url: str, title: str, rounds: int, seen: list):
        assert cli(data_file, "open", url, chat=chat).returncode == 0
        for _ in range(rounds):
            r = out(cli(data_file, "snapshot", "--max", "300", chat=chat))
            seen.append(r.splitlines()[0])
            if chat == "push":                           # and it clicks on its page meanwhile
                snap = out(cli(data_file, "snapshot", chat=chat))
                r = cli(data_file, "click", ref_of(snap, '"Edit intro"'), chat=chat)
                assert r.returncode == 0, out(r)
                cli(data_file, "press", "Escape", chat=chat)
            else:
                cli(data_file, "open", url, chat=chat)    # a scan goes from page to page

    # one after the other, interleaved: the scan's open comes between the push's open and its snapshot
    assert cli(data_file, "open", profile_url, chat="push").returncode == 0
    assert "星河科技" in out(cli(data_file, "open", posting_url, chat="scan"))
    assert out(cli(data_file, "snapshot", "--max", "300", chat="push")).startswith("Alex Chen | Profile — " + profile_url)
    assert out(cli(data_file, "snapshot", "--max", "300", chat="scan")).startswith("星河科技校园招聘 — " + posting_url)
    # and at the same time, with a check for updates by a route running too
    seen: dict[str, list] = {"push": [], "scan": []}
    errors: list = []

    def run(fn, *a):
        try:
            fn(*a)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    checked: list = []

    def check():
        with b.acting("check:linkedin"):
            for _ in range(3):
                checked.append(b.open(profile_url)["url"])
                checked.append(b.run_script("async (h) => location.href"))

    threads = [threading.Thread(target=run, args=(drive, "push", profile_url, "Alex Chen", 3, seen["push"])),
               threading.Thread(target=run, args=(drive, "scan", posting_url, "星河科技", 3, seen["scan"])),
               threading.Thread(target=run, args=(check,))]
    for th in threads:
        th.start()
    for th in threads:
        th.join(180)
    assert not errors, errors
    assert seen["push"] and all(s == "Alex Chen | Profile — " + profile_url for s in seen["push"]), seen["push"]
    assert seen["scan"] and all(s == "星河科技校园招聘 — " + posting_url for s in seen["scan"]), seen["scan"]
    assert checked and all(u == profile_url for u in checked), checked
    # the user still sees and can use every tab; a chat can't take a tab another chat is working in
    tabs = out(cli(data_file, "tabs"))
    assert profile_url in tabs and posting_url in tabs
    scan_tab = next(int(l.split(":")[0].strip(" *")) for l in tabs.splitlines() if posting_url in l)
    b.active = lambda key: key == "scan"                 # the scan chat is still replying
    try:
        assert "is using tab" in out(cli(data_file, "tab", str(scan_tab), chat="push"))
    finally:
        b.active = live.inst.chats.busy
    # the window shows the tab last worked in
    assert live.req("GET", "/api/browser")[1]["url"] in (profile_url, posting_url)


def test_a_chat_carries_its_id_to_the_browser_command(server, fake_claude):
    """The agent's process has the chat's id in its environment, so scripts/browser.py can send it."""
    chats = server.inst.chats
    chat = chats.store.create(title="t")
    chats.send(chat["id"], "hi")
    server.wait_idle(chat["id"])
    assert calls(fake_claude)[-1]["env"].get("RESUME_STUDIO_CHAT") == chat["id"]


@pytest.fixture
def risk_site():
    """The fake sites, and what each page's script reported back (`seen?webdriver=…`)."""
    seen: list[str] = []

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(SITES_DIR), **k)

        def log_message(self, *a, **k):
            pass

        def do_GET(self):
            if "/seen?" in self.path:
                seen.append(self.path.split("?", 1)[1])
                self.send_response(204)
                self.end_headers()
                return
            super().do_GET()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", seen
    srv.shutdown()


def wait_for(cond, what: str, timeout: float = 20.0):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {what}")


def test_sign_in_mode_opens_the_same_profile_without_remote_control(live, data_file, risk_site):
    """A site that drops sign-ins from a driven browser (Xinghe's code never came): sign-in mode is the same
    profile with no debugging port, so the page sees an ordinary browser; switching back drives it again."""
    base, seen = risk_site
    page = base + "/login/risk.html"
    assert cli(data_file, "open", page).returncode == 0
    wait_for(lambda: "webdriver=true" in seen, "the driven page")   # driven: the site can tell
    # only the user switches to it (the window's "No code arriving?"): it closes the page they may be signing in on
    assert live.req("POST", "/api/browser/do", {"cmd": "sign-in", "url": page})[0] == 409
    st, r = live.req("POST", "/api/browser/sign-in", {"url": page})
    assert st == 200 and r["state"] == "signin", r
    wait_for(lambda: "webdriver=false" in seen, "the plain page")  # the same page, now an ordinary browser
    st = live.req("GET", "/api/browser")[1]
    assert st["state"] == "signin" and st["signin_url"] == page
    prof = data_file.parent / "local" / "browser" / "msedge"
    assert not (prof / "DevToolsActivePort").exists() or live.inst.browser._live_port(prof / "DevToolsActivePort") is None
    # nothing drives it meanwhile: commands are refused with what to do
    r = cli(data_file, "snapshot")
    assert r.returncode != 0 and "switch back" in out(r)
    # switching back: the controlled browser again, at the page signed in to
    seen.clear()
    st = live.req("POST", "/api/browser/sign-in/done", {})[1]
    assert st["state"] == "running" and st["url"] == page and st["signin_url"] == ""
    wait_for(lambda: "webdriver=true" in seen, "the page driven again")
    assert "Sign in" in out(cli(data_file, "snapshot"))
    # the user closing the sign-in window themselves just turns the browser off
    live.req("POST", "/api/browser/sign-in", {"url": page})
    holder = wait_for(lambda: profile_holder(prof), "the sign-in browser")   # (Edge may hand over to another process)
    subprocess.run(["taskkill", "/F", "/PID", str(holder)], capture_output=True)
    wait_for(lambda: live.req("GET", "/api/browser")[1]["state"] == "off", "the browser to be off")
    assert cli(data_file, "open", page).returncode == 0   # and the next command starts it as usual
    assert live.req("POST", "/api/browser/sign-in", {"url": "file:///C:/x"})[0] == 409
    live.req("POST", "/api/browser/stop", {})


def test_open_site_shows_a_site_that_refuses_a_driven_browser_in_a_plain_window(live, data_file, risk_site, monkeypatch):
    """BOSS直聘 (2026-11-24): "打开 BOSS直聘" opened it in the controlled browser, and its 职位 page went to
    /web/passport/zp/security.html and back, over and over. A site marked plain_window opens as an ordinary browser
    on the same profile; checking for updates closes that window first, and closing it never reopens the page
    under control."""
    import dataclasses
    base, seen = risk_site
    page = base + "/login/risk.html"
    assert PRESETS["boss"].plain_window and not PRESETS["linkedin"].plain_window
    monkeypatch.setitem(PRESETS, "linkedin", dataclasses.replace(PRESETS["linkedin"], home=page, domains=["127.0.0.1"],
                                                               plain_window=True))
    st, r = live.req("POST", "/api/autofill/linkedin/open", {})
    assert st == 200 and r["browser"]["state"] == "signin" and r["browser"]["signin_purpose"] == "browse", r
    wait_for(lambda: "webdriver=false" in seen, "the plain page")   # the site sees an ordinary browser
    assert "webdriver=true" not in seen
    # the chat's AI is refused with what to do (it never closes the user's window itself)
    res = cli(data_file, "snapshot")
    assert res.returncode != 0 and "plain browser window" in out(res)
    # "Close window": off, and the page isn't opened again in the controlled browser
    seen.clear()
    st = live.req("POST", "/api/browser/sign-in/done", {})[1]
    assert st["state"] == "off" and st["signin_purpose"] == "", st
    time.sleep(1.0)
    assert seen == []
    # opened again, then the window's own work on the site (check for updates): the plain window closes first
    st, r = live.req("POST", "/api/autofill/linkedin/open", {})
    assert st == 200 and r["browser"]["state"] == "signin", r
    try:
        wait_for(lambda: "webdriver=false" in seen, "the plain page again")
    except AssertionError as e:   # timed out once on CI (2026-12-02): what the browser was doing, to find why
        b = live.inst.browser
        log = b.log.read_text(encoding="utf-8", errors="replace")[-3000:] if b.log.exists() else "(no log)"
        raise AssertionError(f"{e}; browser {b.status()}; seen {seen}; holder {profile_holder(b.profile_dir(b.kind))}\n{log}") from e
    live.req("POST", "/api/autofill/linkedin/check", {})
    assert live.req("GET", "/api/browser")[1]["state"] != "signin"
    live.req("POST", "/api/browser/stop", {})


def test_switching_to_a_plain_window_never_closes_it(live, data_file, risk_site, monkeypatch):
    """The browser chip, while BOSS直聘 is open in its plain window (2026-12-01): it used to read "浏览器未启动" and
    call /api/browser/start, which closes that window. /api/browser/plain/front only brings it forward (the
    headless test browser has no window, so the address is handed to it again) and the window stays open."""
    import dataclasses
    base, seen = risk_site
    page = base + "/login/risk.html"
    monkeypatch.setitem(PRESETS, "linkedin", dataclasses.replace(PRESETS["linkedin"], home=page, domains=["127.0.0.1"],
                                                               plain_window=True))
    assert live.req("POST", "/api/browser/plain/front", {})[0] == 409   # no plain window: nothing to switch to
    live.req("POST", "/api/autofill/linkedin/open", {})
    wait_for(lambda: "webdriver=false" in seen, "the plain page")
    st, r = live.req("POST", "/api/browser/plain/front", {})
    assert st == 200 and r["state"] == "signin" and r["signin_purpose"] == "browse", r
    assert "webdriver=true" not in seen   # never the controlled browser
    live.req("POST", "/api/browser/stop", {})
    # a process with no browser window: nothing comes forward, and nothing breaks
    assert front_window_of(os.getpid()) is False


FAKE_ROUTE_SCRIPT = """async (h) => ({
  basics: { headline: h.text(h.one('#headline')) },
  items: [
    ...h.all('li', h.section('Experience')).map((li) => ({ section: 'experience', fields: {
      title: h.text(h.one('b', li)), org: h.text(h.one('.co', li)),
      start: h.text(h.one('.dt', li)).split('–')[0].trim(), description: h.text(h.one('.ds', li)) } })),
    ...h.all('li', h.section('Education')).map((li) => ({ section: 'education', fields: {
      org: h.text(li.children[0]), degree: h.text(li.children[1]) } })),
  ],
  skills: h.all('.pill', h.section('Skills')).map((e) => h.text(e)),
})"""


def test_claude_records_a_route_then_checks_need_no_claude(live, data_file, fake_claude, fake_site):
    b = [sys.executable, str(BROWSER_PY), "--data", str(data_file)]
    page = PRESETS["linkedin"].home
    route_json = json.dumps({"pages": [{"url": page, "reads": ["basics", "experience", "education", "skills"], "script": FAKE_ROUTE_SCRIPT}]})
    run_steps(live, data_file, {
        "记录": [{"argv": b + ["open", page]}, {"argv": b + ["extract", "--stdin"], "stdin": FAKE_ROUTE_SCRIPT},
                 {"argv": b + ["route", "linkedin", "--stdin"], "stdin": route_json}, {"argv": b + ["sync", "linkedin"]}],
    })
    # the first check: Claude reads the site and records the route
    st, r = live.req("POST", "/api/autofill/linkedin/check", {})
    assert st == 200 and r["mode"] == "claude"
    chat = r["chat"]
    assert not chat.get("workspace") and chat["site"] == "linkedin"   # a chat in the data folder, like any other (one chat)
    live.wait_idle(chat["id"], timeout=90)
    first = calls(fake_claude)[-1]
    assert "record" in first["stdin"].lower() and "never by generated class names" in first["stdin"]
    ctx = Path(first["argv"][first["argv"].index("--append-system-prompt-file") + 1]).read_text(encoding="utf-8")
    assert "scripts" in ctx and "browser.py" in ctx and "hunt.py" in ctx and "Resume data file" in ctx   # the browser, the tracker, the resume
    st, ch = live.req("GET", "/api/chats/" + chat["id"])
    assert "never by generated" not in ch["messages"][0]["text"]   # the chat shows only the short message
    runs = calls(Path(str(fake_claude) + ".run"))
    assert all(x["code"] == 0 for x in runs), runs
    extracted = json.loads(runs[1]["out"])
    assert extracted["basics"] == {"headline": "Student at HCU"} and extracted["skills"] == ["Python"]
    assert "Running it read this" in runs[2]["out"] and "CSIRO" in runs[2]["out"]
    assert "synced." in runs[3]["out"]
    v = live.req("GET", "/api/autofill/linkedin")[1]
    assert v["route"]["recorded"] and v["synced"] and v["last_check"]["mode"] == "route"
    loc = v["local"]
    intern = next(i for i in loc["items"] if i["section"] == "experience")
    assert intern["fields"] == {"title": "Research Intern", "org": "CSIRO", "start": "2024-02", "description": "Mapped flood risk."}
    assert [i["section"] for i in loc["items"]] == ["experience", "education"] and loc["skills"] == ["Python"]

    # the user edits the copy here, and someone edits the site: "check for updates" runs the route, no Claude
    live.req("PUT", "/api/autofill/linkedin/local", {"op": "set", "item": "basics", "field": "headline", "value": "ML engineer in training"})
    live.inst.browser._eval_page("DB.positions[0].desc = 'Mapped flood risk for 3 councils.'; paint(); 1")
    n_claude = len(calls(fake_claude))
    st, r = live.req("POST", "/api/autofill/linkedin/check", {"wait": True})
    assert st == 200 and r["mode"] == "route" and r["ok"] and r["synced"] == 1, r
    assert len(calls(fake_claude)) == n_claude   # no Claude
    v = live.req("GET", "/api/autofill/linkedin")[1]
    intern = next(i for i in v["local"]["items"] if i["section"] == "experience")
    assert intern["fields"]["description"] == "Mapped flood risk for 3 councils."
    assert [p["id"] for p in v["pending"]] == ["basics.headline"]   # mine still waits to go up

    # push: Claude gets exactly the ticked changes, then the route checks the site
    run_steps(live, data_file, {"逐条": [{"argv": b + ["report", "linkedin", "basics.headline", "doing"]},
                                       {"argv": b + ["report", "linkedin", "basics.headline", "done"]}]})
    t0 = time.time()
    st, r = live.req("POST", "/api/autofill/linkedin/apply", {})
    assert st == 200, r
    live.wait_idle(r["chat"]["id"], timeout=60)
    last = calls(fake_claude)[-1]
    approved = json.loads(last["stdin"][last["stdin"].index("## The approved changes"):].split("```")[1])
    assert approved == [{"id": "basics.headline", "op": "update", "section": "basics", "now_on_site": "headline",
                         "set": {"headline": "ML engineer in training"}}]
    deadline = time.time() + 30
    while time.time() < deadline and not (live.req("GET", "/api/autofill/linkedin")[1].get("last_check") or {}).get("at", 0) > t0:
        time.sleep(0.3)
    v = live.req("GET", "/api/autofill/linkedin")[1]
    assert v["applying"] == [] and v["pending"] == []
    # fake Claude didn't really type it, so the check after the push shows the site still has the old one:
    # that is a site-side change against what was reported, not a silent loss of the user's text
    assert v["local"]["basics"]["headline"] == "Student at HCU"

    # a redesign: the route stops reading, and the window offers to let Claude record it anew
    live.inst.browser._eval_page("localStorage.setItem('exp-heading', 'Work'); 1")
    st, r = live.req("POST", "/api/autofill/linkedin/check", {"wait": True})
    # signed in all along (no sign on the page, no sign-in check to ask): not a sign-in, so the route is broken
    assert st == 200 and not r["ok"] and not r["signed_out"] and r["sign_in"] in ("in", "unknown"), r
    v = live.req("GET", "/api/autofill/linkedin")[1]
    assert v["route"]["broken"] and v["local"]["items"][0]["section"] == "experience"   # the copy is untouched
    st, r = live.req("POST", "/api/autofill/linkedin/learn", {})
    assert st == 200 and r["mode"] == "claude"
    live.wait_idle(r["chat"]["id"], timeout=60)
    assert "stopped working" in calls(fake_claude)[-1]["stdin"] and json.dumps(FAKE_ROUTE_SCRIPT)[1:40] in calls(fake_claude)[-1]["stdin"]
    st, lst = live.req("GET", "/api/chats")
    assert len([c for c in lst["chats"] if c.get("site") == "linkedin"]) == 3


def test_signed_out_shows_up(live, data_file, fake_site, monkeypatch):
    import dataclasses
    monkeypatch.setitem(PRESETS, "linkedin", dataclasses.replace(PRESETS["linkedin"], home=fake_site + "/login/index.html",
                                                               login_paths=["/login"]))
    st, r = live.req("POST", "/api/autofill/linkedin/open", {})
    assert st == 200 and r["signed_out"] is True
    assert live.req("GET", "/api/autofill")[1]["sites"][0]["signed_out"] is True
    r = cli(data_file, "signed-out", "linkedin")
    assert "sign in" in out(r)
    live.req("POST", "/api/browser/stop", {})   # the user's now (opened for them): nothing else closes it


def test_signing_in_to_a_site_with_no_route_yet_is_seen_by_itself(live, data_file, fake_site, monkeypatch):
    """新和成 (2026-12-17): its first read stopped at the sign-in, so it had no route; the user signed in through
    "Sign in to 新和成" and the bar stayed, because only a site with a route to read again was watched."""
    import dataclasses
    monkeypatch.setitem(PRESETS, "linkedin", dataclasses.replace(PRESETS["linkedin"], home=fake_site + "/login/index.html",
                                                               domains=["127.0.0.1"], login_paths=["/login"]))
    assert not live.inst.fill.load("linkedin").get("route")
    st, r = live.req("POST", "/api/autofill/linkedin/open", {})
    assert st == 200 and r["signed_out"] is True
    live.inst.browser.open(fake_site + "/linkedin/profile.html")       # signed in: the site shows its own page
    wait_for(lambda: not live.req("GET", "/api/autofill")[1]["sites"][0]["signed_out"], "the sign-in seen", timeout=20)
    live.req("POST", "/api/browser/stop", {})


def test_sign_in_addresses_on_any_site():
    from autofill.sites import after_login, login_url
    for u in ("https://www.iguopin.com/login?redirect=https%3A%2F%2Fwww.iguopin.com%2F", "https://x.com/user/signin",
              "https://passport.example.cn/", "https://a.com/auth/realms/x", "https://www.linkedin.com/authwall?trk=1",
              "https://a.com/sso/start", "https://www.zhipin.com/web/passport/zp/verify.html"):
        assert login_url(u), u
    for u in ("https://www.iguopin.com/", "https://c.iguopin.com/resume", "https://a.com/author/jane", "https://a.com/blog/login-tips-2026",
              "https://loginov.example.com/"):
        assert not login_url(u), u
    assert after_login("https://www.iguopin.com/login?redirect=https%3A%2F%2Fwww.iguopin.com%2F") == "https://www.iguopin.com/"
    assert after_login("https://www.iguopin.com/login?redirect=javascript:alert(1)") == ""
    assert after_login("https://www.iguopin.com/resume?redirect=https://x.com/") == ""   # not a sign-in page


def test_the_ai_waits_for_the_sign_in_and_the_flag_follows_it(live, data_file, fake_site):
    """国聘 (2026-11-15): the AI found the sign-in page, ended its reply to ask "tell me when you're signed in", and
    the window kept asking to sign in after the user had. Now the AI waits in the same reply, and the flag clears."""
    import threading
    fill = live.inst.fill
    profile_page = fake_site + "/linkedin/profile.html"
    login_page = fake_site + "/login/index.html?redirect=" + profile_page
    chat = live.inst.chats.store.create(title="Read LinkedIn", site="linkedin")["id"]
    assert "ok:" in out(cli(data_file, "open", login_page, chat=chat))
    r = out(cli(data_file, "signed-out", "linkedin", chat=chat))
    assert "wait-signed-in linkedin" in r and live.req("GET", "/api/autofill/linkedin")[1]["signed_out"] is True

    # the user doesn't sign in: back within the wait, saying so, the flag kept
    fill.sign_in_wait = 2.0
    r = out(cli(data_file, "wait-signed-in", "linkedin", chat=chat))
    assert "not signed in yet" in r and live.req("GET", "/api/autofill/linkedin")[1]["signed_out"] is True

    # the user signs in in the tab and says so ("I've signed in"): the wait returns, the flag clears. The page
    # leaving the sign-in alone doesn't end the wait (a dialog with no password field looked "signed in", 零跑)
    fill.sign_in_wait = 30.0
    b = live.inst.browser
    def sign_in():
        time.sleep(1.0)
        with b.acting(chat), b.handoff.exempt():   # the user's own page change
            b.open(profile_page)
        time.sleep(2.0)
        assert b.handoff.get(b.tab_of[chat]).mode == "signin"   # still theirs
        live.req("POST", "/api/browser/control", {"chat": chat, "action": "give"})
    threading.Thread(target=sign_in, daemon=True).start()
    t0 = time.time()
    r = out(cli(data_file, "wait-signed-in", "linkedin", chat=chat))
    assert "handed the tab back" in r and "not signed in" not in r and 2.5 < time.time() - t0 < 15, r
    assert live.req("GET", "/api/autofill/linkedin")[1]["signed_out"] is False

    # set again, then any command of the site's chat that lands past the sign-in clears it too
    cli(data_file, "signed-out", "linkedin", chat=chat)
    assert "ok:" in out(cli(data_file, "open", profile_page, chat=chat))
    assert live.req("GET", "/api/autofill")[1]["sites"][0]["signed_out"] is False
    # a sign-in page doesn't
    cli(data_file, "signed-out", "linkedin", chat=chat)
    cli(data_file, "open", login_page, chat=chat)
    assert live.req("GET", "/api/autofill/linkedin")[1]["signed_out"] is True


def test_any_site_waits_for_the_sign_in_and_the_chat_says_so(live, data_file, fake_site):
    """2026-11-15: a sign-in stopped the chat on the left, unlike Claude Code / Codex, which wait on a prompt. A page
    that asks to sign in now tells the AI to wait where it lands, the wait works on any site (no id needed), and the
    chat shows "waiting for you to sign in" with the way to the sign-in page until the wait returns."""
    import threading
    chat = live.inst.chats.store.create(title="A company's careers site")["id"]
    login_page = fake_site + "/login/index.html"
    r = out(cli(data_file, "open", login_page, chat=chat))
    assert "asks to sign in" in r and "wait-signed-in" in r and "never end your reply" in r, r

    seen = []
    live.inst.chats.wait_status = lambda cid, text, kind="signin", data=None: seen.append((cid, text, kind, data))
    live.inst.fill.sign_in_wait = 2.0
    r = out(cli(data_file, "wait-signed-in", chat=chat))
    assert "not signed in yet" in r and "without ending your reply" in r, r
    # named by the listed site that owns the page (the fake LinkedIn is on 127.0.0.1 here), else by its host
    assert seen[0][0] == chat and seen[0][2] == "signin" and "LinkedIn" in seen[0][1] and seen[0][3]["url"].startswith(fake_site)
    assert seen[-1][1] is None                                                   # cleared once the command returns

    # handed back between one wait and the next (the AI was told to run it again at once): the next wait returns
    # with it at once, never asking the user to sign in all over again (CI, 2026-12-02)
    live.inst.fill.sign_in_wait = 30.0
    assert live.req("POST", "/api/browser/control", {"chat": chat, "action": "give"})[0] == 200
    t0 = time.time()
    r = out(cli(data_file, "wait-signed-in", chat=chat))
    assert "handed the tab back" in r and "not signed in" not in r and time.time() - t0 < 20, r

    # and handed back while the wait runs
    threading.Timer(1.5, lambda: live.req("POST", "/api/browser/control", {"chat": chat, "action": "give"})).start()
    r = out(cli(data_file, "wait-signed-in", chat=chat))
    assert "handed the tab back" in r and "not signed in" not in r, r


def test_any_reply_in_a_sites_chat_tells_its_page(server, fake_claude):
    """The read chat's second message ended and the page still said "the AI is reading" (国聘, 2026-11-15): only
    the reply the button started told the page. Every reply that starts or ends in a site's chat does now."""
    told = []
    bus = server.inst.chats.bus
    real = bus.publish
    bus.publish = lambda ev, data: (told.append((ev, data)) if ev == "autofill" else None, real(ev, data))[1]
    try:
        cid = server.inst.chats.store.create(title="Read LinkedIn", site="linkedin")["id"]
        code, _ = server.req("POST", f"/api/chats/{cid}/send", {"text": "我已经登录了"})   # typed, not a button's
        assert code == 200
        server.wait_idle(cid)
        end = time.time() + 5
        while time.time() < end and len([d for e, d in told if d.get("site") == "linkedin"]) < 2:
            time.sleep(0.05)
        assert len([d for e, d in told if d.get("site") == "linkedin"]) >= 2   # it started, and it ended
        assert server.req("GET", "/api/autofill/linkedin")[1]["reading"] is False
    finally:
        bus.publish = real


def test_degree_first_resumes_and_fields_a_site_lacks(data_file):
    doc = load(data_file)
    edu = next(e for e in doc["entries"] if e["id"] == "EXP-001")
    edu["title"], edu["subtitle"] = edu["subtitle"], edu["title"]   # "Master of Computer Science" on top, the school under it
    want = profile.desired(doc, next(v for v in doc["subsets"] if v["id"] == "ALL"), "en", LI)
    by_key = {i["key"]: i for i in want["items"]}
    assert by_key["EXP-001"]["fields"]["org"] == "Harbour City University"
    assert by_key["EXP-001"]["fields"]["degree"] == "Master of Computer Science"
    # LinkedIn's projects have no role field: it leads the description instead of disappearing
    p2e = by_key["EXP-002"]["fields"]
    assert "role" not in p2e and p2e["description"].startswith("Solo developer\n• Built")
    assert by_key["EXP-002"]["label"] == "QuizLoom"
    boss = profile.desired(doc, next(v for v in doc["subsets"] if v["id"] == "ALL"), "zh", PRESETS["boss"])
    assert next(i for i in boss["items"] if i["key"] == "EXP-002")["fields"]["role"] == "独立开发"
    _, errs = profile.validate_current({"items": [{"section": "projects", "fields": {"role": "x"}}]}, LI)
    assert errs and "not known for projects on LinkedIn" in errs[0]


def test_browser_commands_become_steps():
    from core.browser import steps_of

    def one(cmd):
        got = steps_of(cmd)
        assert len(got) == 1, got
        return got[0]

    b = 'python "E:\\Forge\\resume-studio\\scripts\\browser.py" --data "E:\\data\\resume.yaml"'
    assert one(b + " click 12") == {"cmd": "click", "ref": "12"}
    assert one(b + " open https://www.linkedin.com/in/me/") == {"cmd": "open", "url": "https://www.linkedin.com/in/me/"}
    assert one(b + " snapshot --dialog") == {"cmd": "snapshot", "part": "dialog"}
    assert one(b + ' type 13 --text "AI Agent Engineer"') == {"cmd": "type", "ref": "13", "text": "AI Agent Engineer"}
    assert one(b + " type 14 --stdin <<'EOF'\nline one; two | three\nline two\nEOF") == \
        {"cmd": "type", "ref": "14", "text": "line one; two | three\nline two"}
    assert one(b + ' select 15 "March"') == {"cmd": "select", "ref": "15", "option": "March"}
    assert one(b + ' report linkedin skills failed --note "no card"') == \
        {"cmd": "report", "site": "linkedin", "id": "skills", "state": "failed", "note": "no card"}
    assert one(b + " profile linkedin --stdin <<'JSON'\n{}\nJSON")["site"] == "linkedin"
    assert one(b + " screenshot 2>&1 | head -5") == {"cmd": "screenshot"}
    assert steps_of("git status") == [] and steps_of("python scripts/render.py ALL") == []
    # what Claude really writes: the command in a variable, several calls, loops, filters
    real = ("B='python E:/Forge/resume-studio/scripts/browser.py --data E:/Forge/resume-studio/resume.yaml'; "
            "for s in experience education; do $B open \"https://l.com/details/$s/\" | head -3; done; "
            "$B text | grep -i 'a|b'; $B type 13 --text \"a; b && c\" && $B screenshot")
    assert steps_of(real) == [{"cmd": "open", "url": "https://l.com/details/$s/", "loop": True}, {"cmd": "text"},
                              {"cmd": "type", "ref": "13", "text": "a; b && c"}, {"cmd": "screenshot"}]
    # older chats kept only the first 160 characters of a command: a cut-off call is left out
    assert steps_of("B='python E:/x/scripts/browser.py --data E:/x/r.yaml'; $B text | sed -n 1p; $B screensho") == [{"cmd": "text"}]


def test_a_copy_read_by_an_older_version_counts_as_read(server, data_file):
    # older versions kept the time of Claude's first read as read_at: the table and the page must agree it was read
    server.req("POST", "/api/autofill/linkedin/current", SITE_NOW)
    f = data_file.parent / "resume-studio-data" / "autofill" / "linkedin.json"
    st = json.loads(f.read_text(encoding="utf-8"))
    st["read_at"] = st.pop("synced_at")
    st.pop("last_check", None)
    f.write_text(json.dumps(st), encoding="utf-8")
    row = next(s for s in server.req("GET", "/api/autofill")[1]["sites"] if s["id"] == "linkedin")
    v = server.req("GET", "/api/autofill/linkedin")[1]
    assert v["synced"] and v["synced_at"] == st["read_at"] and row["synced_at"] == st["read_at"]

def test_the_sites_summary_only_looks_at_the_resume(server, monkeypatch):
    """The Applying tables ask for every site's pending changes: each field of a form copied the whole resume, 35
    copies a look on a real one, four fifths of the time the tables waited for (2026-12-30)."""
    fill = server.inst.fill
    server.req("PUT", "/api/facts/political", {"value": "共青团员"})
    fill.save("linkedin", base={"items": [], "basics": {}, "skills": [], "form": {"政治面貌": "", "籍贯": ""}, "attachment": ""},
              local={"items": [], "basics": {}, "skills": []})
    before = json.dumps(server.inst.studio.store.load()[0], default=str, sort_keys=True)
    copies = []
    real = server.inst.studio.store.load
    monkeypatch.setattr(server.inst.studio.store, "load", lambda: (copies.append(1), real())[1])
    st, r = server.req("GET", "/api/hunt")
    assert st == 200 and next(p for p in r["platforms"] if p["id"] == "linkedin")
    assert any(p["section"] == "form" for p in fill.pending(fill.site("linkedin")))
    assert not copies
    assert json.dumps(real()[0], default=str, sort_keys=True) == before        # looked at, never changed
