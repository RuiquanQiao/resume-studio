"""Layout checks: every screen and every state of it, at several window sizes and languages, looked at
by tests/e2e/layout_check.js for squeezed text, labels broken over two lines, content cut off or sticking
out, panes scrolling sideways and controls on top of each other. See TESTING.md, "Layout checks".

The states are a catalogue (STATES below). Each one brings something that only shows in some situations
(a notice, a banner, a warning, a conflict, an empty list) onto the screen, names the selectors that prove
it is there, and is then checked like everything else. test_every_notice_is_in_the_catalogue fails when the
web code gains such a piece that no state shows.

Run:  .venv/Scripts/python -m pytest tests/e2e/test_layout.py
Each finding saves a screenshot of the window as it was to tests/artifacts/layout/.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pytest

from conftest import COUNT_REQUESTS, ROOT, e2e_browser, quiet
from test_ui import FILL_NOW, add_long_bullet, choose, connected, open_entry, open_facts, open_job_search, state, wait_until  # noqa: F401

pytestmark = pytest.mark.e2e
WEB = ROOT / "web"
SHOTS = ROOT / "tests" / "artifacts" / "layout"
CHECK = (Path(__file__).resolve().parent / "layout_check.js").read_text(encoding="utf-8")
SCROLLED = (Path(__file__).resolve().parent / "layout_scrolled.js").read_text(encoding="utf-8")

# The window sizes and interface languages every state is looked at in. German has the longest words,
# Chinese the narrowest lines; 1280 is a laptop, 1920 a desktop.
# 800 is half a screen (the window snapped beside another): the narrow layout, the chat floating closed.
LOOKS = [((1280, 800), "zh"), ((1440, 900), "zh"), ((800, 860), "zh"), ((1280, 800), "en"), ((1920, 1080), "en"),
         ((1280, 800), "de")]
# ... and once more with the side panes dragged to their widest, the middle at its 600px floor: a wide window
# whose chat and preview were pulled open, as the user works (2026-12-15: 大纲 stacked in the outline strip,
# 教育背景 in Interviews, at none of the sizes above)
TIGHT = [((1920, 1080), "zh")]
SQUEEZE_MIDDLE = """() => {
  const ws = document.querySelector('#workspace');
  ws.style.setProperty('--w-left', '560px');
  ws.style.setProperty('--w-right', (innerWidth - 560 - 600 - 10 - 16) + 'px');
  const iv = document.querySelector('#interviewspace');   // Interviews' list at its 260px floor
  if (iv) iv.style.setProperty('--iv-list', '260px');
}"""
UNSQUEEZE = """() => { const ws = document.querySelector('#workspace'); ws.style.removeProperty('--w-left'); ws.style.removeProperty('--w-right');
  const iv = document.querySelector('#interviewspace'); if (iv) iv.style.removeProperty('--iv-list'); }"""

# Meant to break a rule, with the reason. Keep this short: each line is a place the checker can't see.
SKIP = {
    "#pages": "the preview is pictures of pages; it zooms and scrolls on purpose",
    "#jobspace iframe": "career-ops' own interface, not ours",
}


# ---------------------------------------------------------------- the window
@pytest.fixture(scope="session")
def layout_ctx():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p, e2e_browser(p, "layout") as ctx:   # not test_ui's: both live for the whole run
        yield ctx


@pytest.fixture
def win(layout_ctx, server):
    # looked at as in the window (scripts/_titlebar.py): the header's right end belongs to the window's buttons,
    # so the row has 138px less than in a browser tab
    server.inst.titlebar["on"] = True
    pg = layout_ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    pg.add_init_script(COUNT_REQUESTS)
    pg.goto(server.url)
    pg.evaluate("localStorage.clear()")
    yield pg
    pg.close()
    assert not errors, errors


def open_window(pg, server, lang):
    server.req("PUT", "/api/prefs", {"ui_lang": lang})
    pg.set_viewport_size({"width": 1440, "height": 900})
    pg.evaluate("localStorage.clear()")               # the last state's panes and workspace are not this one's
    pg.reload()
    pg.wait_for_selector("body[data-ws=resume] #middle")
    pg.wait_for_function("() => typeof S !== 'undefined' && S")


def settle(pg):
    """Let the layout finish: two frames, then whatever transition is running."""
    pg.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")
    pg.wait_for_timeout(250)


def look(pg, where, scrolled=False):
    settle(pg)
    found = pg.evaluate(CHECK, {"skip": list(SKIP)})
    if scrolled:
        found += pg.evaluate(SCROLLED, {"skip": list(SKIP)})
    # `app-region` reaches every box inside what has it, and the window is told each one's place anew whenever it moves:
    # on anything that scrolls, the wheel waits for that (65-99 ms a step, 2026-12-30; .bar-shield in style.css)
    found += pg.evaluate("""() => { const root = document.documentElement, had = root.classList.contains("own-titlebar"), out = new Map();
        root.classList.add("own-titlebar");
        for (const e of document.querySelectorAll("body *")) {
          if (e.closest(".topbar, .bar-shield") || getComputedStyle(e).appRegion === "none") continue;
          const top = e.closest(".float, [aria-modal=true], .toast, .tip") || e;
          out.set(top, (out.get(top) || 0) + 1);
        }
        if (!had) root.classList.remove("own-titlebar");
        return [...out].map(([e, n]) => ({ kind: "scrolls slowly", el: e.className || e.tagName, detail: `${n} boxes reported to the window as part of its title bar` })); }""")
    # a falsy part handed to replaceChildren/append shows as the word itself (the date panel's "null", 2026-12-17)
    found += pg.evaluate("""() => { const out = [], w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        for (let n; (n = w.nextNode());) {
          const e = n.parentElement;
          if (/^(null|false|undefined|NaN)$/.test(n.textContent.trim()) && e && e.getClientRects().length && !e.closest("pre, code, textarea, .cm-editor"))
            out.push({ kind: "stray word", el: e.className || e.tagName, detail: n.textContent.trim() });
        }
        return out; }""")
    lines = [f"{where}: {f['kind']}: {f['el']} — {f['detail']}" for f in found]
    if found:
        SHOTS.mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(SHOTS / (re.sub(r"[^\w.-]+", "_", where) + ".png")))
        with (SHOTS / "findings.txt").open("a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    return lines


# ---------------------------------------------------------------- the catalogue
@dataclass
class Ctx:
    server: object
    data: dict = field(default_factory=dict)


@dataclass
class State:
    name: str
    show: Callable                        # (pg, ctx): brings it on screen; runs again after each language's reload
    covers: list[str]                     # selectors that prove it is on screen
    prepare: Callable | None = None       # (ctx): data changes, made once
    needs: tuple = ()                     # fixtures it needs set up before the server starts ("connected")


def nothing(pg, c):
    pass


def fitted(pg):
    """A table on screen is fitted to the window's new width: dbvRefit draws it again about 120 ms after a resize, and a
    look taken before that found it running 157 px past its pane (2026-12-02). A table out of sight, or one held still
    by an open cell editor (dbvBusy), is not waited for."""
    pg.wait_for_function("""() => {
        const shown = [...document.querySelectorAll('.dbv-wrap')].some((w) => w.offsetParent);
        return !shown || typeof dbvPane !== 'function' || dbvBusy() || dbvLastPane === dbvPane(); }""", polling=100, timeout=WAIT_MS)


def js(code):
    """Code run in the window, once it is quiet: what it sets is never drawn over by a load still coming."""
    def run(pg, c):
        quiet(pg)
        return pg.evaluate(code)
    return run


def then(*steps):
    def run(pg, c):
        for s in steps:
            s(pg, c)
    return run


# a wait ends as soon as the thing shows, so its limit costs nothing when all is well; 60 s, because on a busy
# machine (groups side by side, a game running) a render or a conflict took more than 20 (2026-11-10)
WAIT_MS = 60000


def wait(sel):
    # any one shown: a page kept hidden for going back can hold the same element first (CI, 2026-12-01)
    return lambda pg, c: pg.wait_for_selector(sel + " >> visible=true", timeout=WAIT_MS)


def click(sel):
    return lambda pg, c: pg.click(sel)


def key(k):
    return lambda pg, c: pg.keyboard.press(k)


def say(text):
    def run(pg, c):
        pg.wait_for_function("() => ui.chat.available")
        pg.fill("#chat-input", text)
        pg.keyboard.press("Enter")
    return run


# -- Resume
def long_entry(c):
    s = state(c.server)
    e = next(x for x in s["doc"]["entries"] if x["id"] == "EXP-002")
    e["title"] = {"en": "Multimodal retrieval-augmented generation platform for enterprise knowledge bases",
                  "zh": "面向企业知识库的多模态检索增强生成平台（含评测与推理服务）"}
    e["subtitle"] = {"en": "Founding full-stack engineer, later technical lead for the inference and evaluation teams",
                     "zh": "创始全栈工程师，后任推理与评测团队技术负责人"}
    e["location"] = "Harbour City, New South Wales"
    c.server.req("PUT", "/api/item", {"kind": "entry", "id": "EXP-002", "data": e, "base": s["hashes"]["entry"]["EXP-002"]})


def evidence(states: dict):
    """The project-folder state the library shows for some entries (normally from git; set here)."""
    # the window's own first check would overwrite these: wait until it has run
    return js(f"""async () => {{ const st = {json.dumps(states)};
        while (!ui.started) await new Promise(r => setTimeout(r, 20));
        if (evidenceBusy) await evidenceBusy;
        for (const [id, s] of Object.entries(st)) ui.evidence[id] = {{state: s, paths: [{{path: 'D:/Projects/demo', state: s}}]}};
        renderLibrary(); }}""")


def conflict(pg, c):
    open_entry(pg, "EXP-002")
    # listening already: once connected the page saves what it holds, and nothing conflicted (CI, 2026-12-29)
    pg.wait_for_function("() => ui.events && ui.events.readyState === 1", timeout=60000)
    # unsaved here, and staying so: on a slow computer the save was made before the change on disk, and nothing conflicted
    pg.fill("#active input[data-key=location]", "Harbour City")
    pg.evaluate("() => { for (const ed of ui.eds.values()) clearTimeout(ed.timer); }")
    c.data["n"] = c.data.get("n", 0) + 1
    f = Path(c.server.inst.studio.store.path)
    f.write_text(re.sub(r"Solo developer|Changed elsewhere \d+", f"Changed elsewhere {c.data['n']}", f.read_text(encoding="utf-8")),
                 encoding="utf-8")                                    # ...while the same entry changes on disk


def empty_library(c):
    for e in state(c.server)["doc"]["entries"]:
        c.server.req("DELETE", f"/api/entries/{e['id']}")


def broken_subset(c):
    """A subset listing entries the library doesn't have: the library warns about each."""
    v = next(x for x in state(c.server)["doc"]["subsets"] if x["id"] == "RES-TECH-EN")
    v["entries"] = [*v.get("entries", []), "EXP-099-A-VERY-LONG-ENTRY-ID-THAT-NOBODY-SHORTENED", "EXP-100"]
    s = state(c.server)
    c.server.req("PUT", "/api/item", {"kind": "subset", "id": v["id"], "data": v, "base": s["hashes"]["subset"][v["id"]]})


def long_subset_name(c):
    """A subset whose name runs long: the chips that quote it ("not in …") must stay on one line."""
    v = next(x for x in state(c.server)["doc"]["subsets"] if x["id"] == "RES-TECH-EN")
    v["label"] = "Graduate software engineering roles at Sydney and Melbourne fintechs, second round"
    v["entries"] = v.get("entries", [])[1:]   # one entry left out, so its card can be unfolded
    s = state(c.server)
    c.server.req("PUT", "/api/item", {"kind": "subset", "id": v["id"], "data": v, "base": s["hashes"]["subset"][v["id"]]})


def keep_version(c):
    c.server.req("POST", "/api/subsets/RES-TECH-EN/versions", {"note": "Sent to the first round of applications"})


# -- Job search
# kept through the job search's own refreshes of /api/jobs (one can land after this, and would take them away)
JOBS_TROUBLE = js("""() => { const trouble = (st) => {
      st.checks = [{id: 'tracker', ok: false}, {id: 'reports', ok: false}];
      st.cv = {...(st.cv || {}), sync: true, conflicts: ['cv.md']}; };
    // a refresh already on its way when this runs lands after it: whatever J.data becomes keeps the trouble
    let data = J.data;
    Object.defineProperty(J, 'data', { configurable: true, get: () => data,
      set: (v) => { if (v && v.status) trouble(v.status); data = v; } });
    trouble(J.data.status);
    paintJobspace(); }""")


# -- Applying
def companies(c):
    for name, roles in (("星河科技 Xinghe Technology (Nebula, Xinghe) — campus recruiting 2027", ["服务端研发工程师（上海）", "算法工程师 — 推荐与广告方向"]),
                        ("Atlassian", ["Graduate Software Engineer"])):
        co = c.server.req("POST", "/api/hunt/companies", {"name": name, "site": "careers.example.com/campus", "subset": "RES-TECH-EN"})[1]
        cid = (co.get("company") or co)["id"]
        for r in roles:
            c.server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": r})


def company_profiles(c):
    """The first company's 网申 profile copied and read once, on 北森; the second on 北森 too, starting from it."""
    companies(c)
    for cid in ("C1", "C2"):
        c.server.req("PUT", f"/api/hunt/companies/{cid}", {"sites": [{"url": "https://careers.example.com/campus", "kind": "campus", "system": "北森"}]})
    sid = c.server.req("POST", "/api/autofill/sites", {"company": "C1"})[1]["site"]["id"]
    c.server.req("POST", f"/api/autofill/{sid}/current", {
        "url": "https://careers.example.com/campus/resume", "basics": {"about": "热爱编程，" * 40},
        "items": [{"section": "education", "key": None, "fields": {"org": "Hilltop Capital University", "degree": "MSc Computer Science", "start": "2025-07"}}],
        "site": {"sections": ["education", "experience", "projects"], "basics": ["about"], "limits": {"basics.about": 500}}})
    c.server.req("POST", "/api/autofill/sites", {"company": "C2"})


LOGO = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                     "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def ai_changes(c):
    """What a chat changed (jobhunt/history.py): long values, a URL with nothing to break on, a role, a status, one undone."""
    companies(c)
    do = lambda cmd, args: c.server.req("POST", "/api/hunt/do", {"cmd": cmd, "args": args, "chat": "layout"})[1]  # noqa: E731
    do("fill", {"ref": "C1", "fields": {
        "industry": "智能卫浴及家居制造、商用车自动驾驶、人工智能与物流科技、跨境电商、消费电子配件" * 2,
        "aliases": ["苏州智加科技有限公司", "九牧集团有限公司", "JOMOO", "Shenzhen Sinexcel Electric Co., Ltd."],
        "sources": {"industry": "https://www.example.com/front/95fb9a2da3de485698f23b46b101a99f/" + "a" * 120}}})
    aid = do("add-role", {"company": "C1", "role": "算法工程师（自动驾驶规划控制方向，2027届校园招聘，苏州 / 上海 / 北京）"})["app"]["application"]["id"]
    do("status", {"ref": aid, "status": "interview"})
    do("edit-company", {"ref": "C1", "note": "零售岗位先在厦门培训，再分配地区；具体岗位、薪酬和工作地点需向招聘方确认。"})
    first = c.server.req("GET", "/api/hunt/history")[1]["history"][-1]["id"]   # the fill: oldest last
    assert c.server.req("POST", f"/api/hunt/history/{first}/undo")[0] == 200


def filled_companies(c):
    """Companies the way Claude's fill and a scan leave them: logos, strength, roles, open postings, news."""
    companies(c)
    hunt = c.server.inst.hunt
    hunt.fill("C1", {"industry": "电商 / 互联网平台", "strength": "市值约 1,600 亿美元 (NASDAQ: XHT, 2026-10-17)", "location": "上海",
                     "size": "约 2.3 万人", "sites": [{"url": "https://careers.xinghe.example/campus", "kind": "campus", "system": "own site"},
                                                   {"url": "https://careers.xinghe.example/intern", "kind": "intern", "system": "own site"}],
                     "sources": {"strength": "https://example.com/quote"}})
    hunt.save_logo("C1", LOGO, "image/png")
    hunt.fill("C2", {"industry": "Software", "strength": "Market cap about US$45 bn (NASDAQ: TEAM, 2026-10-17)", "location": "Sydney"})
    hunt.add_company({"name": "Moonshot AI 月之暗面"})
    posts = hunt.scanner.postings
    roles = ["服务端研发工程师（上海）", "算法工程师 — 推荐与广告方向", "AI Agent 研发工程师（新设岗位）", "数据分析师", "客户端研发工程师 iOS / Android",
             "前端研发工程师", "产品经理培训生", "安全工程师", "运营管培生", "视觉设计师"]
    posts.merge("C1", [{"title": r, "url": f"https://careers.xinghe.example/campus/job/{i}", "location": "上海", "category": "研发" if i < 7 else "产品",
                        "batch": "campus", "deadline": "2030-10-31" if i % 3 == 0 else ""} for i, r in enumerate(roles)], how="route")
    posts.set_scan_state("C1", route={"pages": [{"url": "https://careers.xinghe.example/campus/jobs", "script": "async () => ({postings: []})"}]})
    posts.merge("C2", [{"title": "Graduate Software Engineer", "url": "https://jobs.lever.co/atlassian/1", "location": "Sydney, Australia"}], how="lever")
    posts.set_scan_state("C3", needs="claude", at="")
    posts.settings(keywords="研发, 算法, Agent, Engineer")


def strong_companies(c):
    """What a company is in and how strong it is, as data (2026-12-22): one listed with every point, one not listed."""
    filled_companies(c)
    hunt = c.server.inst.hunt
    src = "https://example.com/annual-report-2025"
    hunt.fill("C1", {"industries": ["ecommerce", "software", "ai", "cloud"], "facts": {
        "listed": "yes", "ticker": "NASDAQ: XHT", "founded": 2015, "standing": ["global500", "sp500"], "growth": 9.3, "group": True,
        "employees": {"value": 23482, "as_of": "2025-12", "source": src},
        "cap": {"value": 1.6e11, "currency": "USD", "as_of": "2026-10-17", "source": src},
        "revenue": {"value": 423701834000, "currency": "CNY", "as_of": "2025-12", "source": src},
        "profit": {"value": -72201282000, "currency": "CNY", "as_of": "2025-12", "source": src},
        "assets": {"value": 974827557000, "currency": "CNY", "as_of": "2025-12", "source": src}}})
    c.server.req("PUT", "/api/hunt/companies/C2", {"facts": {"listed": "no", "funding": "Series D, 2026-03, led by a very long investor name Partners LP",
                                                    "valuation": {"value": 3.2e9, "currency": "USD"}}})


def picked_roles(c):
    """Two tracks, long names, and a company read in part: what "Matching roles" shows at its fullest."""
    filled_companies(c)
    posts = c.server.inst.hunt.scanner.postings
    posts.settings(tracks=[{"name": "研发与算法（包括推荐、广告、搜索和 AI Agent 方向的所有岗位）", "keywords": "研发, 算法, Agent", "exclude": "安全"},
                           {"name": "Graduate engineering", "keywords": "Engineer"}])
    posts.set_scan_state("C1", short=[10, 448])


def picked_ranked(c):
    """The track goes out with a resume and some roles' descriptions were read: fit badges, the sort, what's unread."""
    picked_roles(c)
    hunt = c.server.inst.hunt
    hunt.scanner.postings.settings(tracks=[{"name": "研发与算法（包括推荐、广告、搜索和 AI Agent 方向的所有岗位）", "keywords": "研发, 算法, Agent",
                                            "exclude": "安全", "subset": "RES-TECH-EN"}, {"name": "Graduate engineering", "keywords": "Engineer"}])
    # P1 and P2 are in the applications already (hidden until "Show added"): the badges go on roles still to add
    hunt._write("jds.json", {"P3": {"jd": "Python, PyTorch, scikit-learn, React, Docker", "read": "2026-11-04 10:00"},
                             "P5": {"jd": "C++, CUDA, Kubernetes, Spark, Hadoop, Flink, Kafka, Scala", "read": "2026-11-04 10:00"},
                             "P6": {"error": "the page didn't open", "read": "2026-11-04 10:00"}})


def picked_reading(c):
    """A run reading the matching roles' descriptions is on (after a scan, or the button): its progress and Stop."""
    picked_ranked(c)
    c.server.inst.hunt.descriptions.run = {"total": 583, "done": 127, "read": 120, "failed": 7}


def tracks_by_nature(c):
    """A track for state employers only, one for any company; one company's nature filled in, one's not (2026-11-13)."""
    filled_companies(c)
    hunt = c.server.inst.hunt
    hunt.update_company("C2", {"nature": "foreign"})
    hunt.scanner.postings.settings(tracks=[
        {"name": "信息科技 / 软件开发（国央企，含研究院与各地分公司）", "keywords": "研发, 开发工程师", "natures": ["soe", "public", "academic"]},
        {"name": "Graduate engineering", "keywords": "Engineer, 算法, 前端, 客户端, 产品"}])


def work_status(c):
    """The profile says where the user may work (a citizen of China, a work visa for Australia), and an Australian
    employer takes citizens only: the company's page and its picked roles say so."""
    tracks_by_nature(c)
    st = c.server.inst.studio
    prof = dict(st.state()["doc"]["profile"])
    prof["work"] = {"rights": [
        {"country": "CN", "status": "citizen"},
        {"country": "AU", "status": "work", "visa": "Temporary Graduate visa (subclass 485), Post-Higher Education Work stream, full work rights",
         "from": "2027-07~", "until": "2029-07~"},
        {"country": "GB", "status": "study", "from": "2026-09", "until": "2027-12"}]}
    st.update_item("profile", None, prof, None)
    c.server.inst.hunt.update_company("C1", {"nature": "au.aps"})


def show_work(pg, c):
    pg.evaluate("() => select('profile')")
    pg.wait_for_selector("[data-key='work-rights'] .wr-row .wr-country:not(:has(.ph))", timeout=WAIT_MS)
    pg.evaluate("() => document.querySelector('[data-key=work-rights]').scrollIntoView({block: 'center'})")


def work_in_australia(c):
    """The profile names Australia only: China's own kinds of employer fold under "Other countries"."""
    tracks_by_nature(c)
    st = c.server.inst.studio
    prof = dict(st.state()["doc"]["profile"])
    prof["work"] = {"rights": [{"country": "AU", "status": "citizen"}], "targets": ["AU"]}
    st.update_item("profile", None, prof, None)


def no_tracks(c):
    filled_companies(c)
    c.server.inst.hunt.scanner.postings.settings(tracks=[])


def picked(pg, c):
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=picked]")
    pg.wait_for_selector(".picked-row, .trk-empty", timeout=20000)


def long_table(c):
    """Enough roles that the progress table scrolls inside its frame."""
    filled_companies(c)
    for i in range(30):
        c.server.req("POST", "/api/hunt/companies/C1/roles", {"role": f"岗位 {i:02d} — 一个很长的岗位名字，看它换行"})


def failed_scan(c):
    filled_companies(c)
    c.server.inst.hunt.scanner.postings.failed("C1", "the site asks to sign in", how="route", signed_out=True)


def scan_read_in_part(c):
    """One page of the route timed out (a slow site): what the others read is kept, and the error is shown."""
    filled_companies(c)
    url = "https://careers.xinghe.example/social/jobs/一个很长的地址/" + "x" * 120
    c.server.inst.hunt.scanner.postings.set_scan_state("C1", how="route", unread=[17, 20],
                                                       error=f"the page {url} didn't open in 3 tries: Page.navigate timed out")


def a_site_read_nothing(c):
    """货拉拉, 2026-11-10: one site read nothing this scan, another only some pages, both with long addresses: the
    status names them, and their rows say it beside "scanned automatically"."""
    filled_companies(c)
    hunt = c.server.inst.hunt
    none = "https://join.xinghe-technology-group-holdings.example/#/" + "y" * 80
    part = "https://xinghe-technology-group-holdings.zhiye.example/social/jobs/" + "z" * 80
    hunt.update_company("C1", {"sites": [*hunt.company("C1")["sites"], {"url": none, "kind": "social"}, {"url": part, "kind": "intern"}]})
    hunt.scanner.postings.set_scan_state("C1", how="mokahr", missed={none: "none", part: "part"},
                                         error=f"{none}: its list gave no answer for page 1: The read operation timed out")


def sites_the_ai_tried(c):
    """A company with open roles whose other sites can't be read: one the AI was asked to learn and couldn't (思摩尔国际,
    2026-11-04), one never tried, with a long address. The table says so beside the count, every place tells them apart."""
    filled_companies(c)
    hunt = c.server.inst.hunt
    intern = "https://careers.xinghe.example/intern"
    long = "https://app.mokahr.example/campus_apply/xinghe-technology-group-holdings/150918/" + "x" * 90
    hunt.update_company("C1", {"sites": [*hunt.company("C1")["sites"], {"url": long, "kind": "social", "list": long}]})
    hunt.scanner.postings.set_scan_state("C1", needs="claude", unrouted=[intern, long], tried={intern: "2026-11-04T11:44:12"})


def sites_with_proof(c):
    """连尚网络 (2026-11-24): a site the AI showed lists no roles (its evidence, long, opened), one under another domain
    with who runs it (long), and one under another domain with nothing said."""
    filled_companies(c)
    hunt = c.server.inst.hunt
    own = hunt.company("C1")["sites"]
    proof = ("Opened https://careers.xinghe.example/campus: only job categories and the mailbox hr@xinghe.example.\n"
             "GET https://careers.xinghe.example/api/jobs/list-every-open-position-with-its-details?page=1 returned 404. " * 2)
    hunt.update_company("C1", {"sites": [{**own[0], "no_list": {"at": time.strftime("%Y-%m-%d"), "evidence": proof}}, *own[1:],
        {"url": "https://jobs.xinghe-games-very-long-subsidiary-domain.example/list/" + "g" * 60, "kind": "social", "system": "own site",
         "owner": "星河游戏官网，由集团旗下星河互动娱乐（上海）有限公司运营：页脚注明运营主体，集团招聘页链接至此，二者使用同一招聘邮箱域名",
         "owner_source": "https://careers.xinghe.example/about/our-group-companies-and-their-careers-sites"},
        {"url": "https://other-domain.example/jobs", "kind": "social", "system": "own site"}]})


def systems_to_report(c):
    """Three companies whose AI-recorded routes call one API no built-in scan reads, a long path among them: the
    companies table offers to report the system to the developer (jobhunt/report.py, 2026-11-12)."""
    filled_companies(c)
    hunt = c.server.inst.hunt
    long = "/api/recruitment-platform/v3/campus-and-experienced/positions/search-with-filters-and-pagination"
    for cid in ("C1", "C2", "C3"):
        hunt.scanner.postings.set_scan_state(cid, route={"pages": [{"url": f"https://{cid.lower()}.joinus.example/job",
            "script": f"async (h) => {{ await fetch('https://api.joinus.example{long}?t=8812{cid[1:]}3456'); "
                      "await fetch('/api/v2/job/search'); return {postings: []}; }"}]})


def read_failed(c):
    """A role added from the open postings (its row says so), whose page then didn't read."""
    filled_companies(c)

    class NoPage:
        def read_page(self, url, script, timeout=60.0, **kw):
            raise RuntimeError("couldn't open https://careers.xinghe.example/campus/job/2: net::ERR_NAME_NOT_RESOLVED")
    c.server.inst.hunt.scanner.browser = NoPage()
    aid = c.server.req("POST", "/api/hunt/postings/P3/apply")[1]["application"]["id"]
    end = time.time() + 10
    while time.time() < end and not c.server.req("GET", f"/api/hunt/apps/{aid}")[1]["reading"].get("error"):
        time.sleep(0.05)


def role_with_fit(c):
    """A role with its description, scored by the rules against its resume and read by the AI: long words, many."""
    filled_companies(c)
    jd = ("岗位职责：负责推荐系统的召回与排序模型。任职要求：熟悉 Python、PyTorch、scikit-learn 和 TensorFlow；了解 Kubernetes、"
          "Spark、Flink、Hadoop、Elasticsearch；熟悉 VeryLongDistributedTrainingFrameworkNameWithNoSpaces 与 Docker")
    c.server.inst.hunt.update_application("A1", {"subset": "RES-TECH-EN", "jd": jd, "fit_ai": {
        "score": 64, "subset": "RES-TECH-EN", "why": "推荐算法岗，偏召回与排序的工程落地。" * 6,
        "have": ["PyTorch 迁移学习项目（准确率 98%）", "多阶段 AI Agent（题库生成）", "U-Net inpainting"],
        "gaps": ["没有线上推荐系统经验", "没有 Spark / Flink 大数据处理经验", "VeryLongDistributedTrainingFrameworkNameWithNoSpaces", "没有 A/B 实验"]}})


def directory_added(c):
    """A company of the employer directory on the list already: its row says so."""
    c.server.req("POST", "/api/hunt/companies", {"name": "Commonwealth Bank"})


def directory_close(c):
    """Two companies on the list whose names are close to a directory row's, one with long other names."""
    c.server.req("POST", "/api/hunt/companies", {"name": "Commonwealth", "aliases": [
        "Commonwealth Securities Limited (CommSec) Australian Retail Brokerage Division", "联邦银行澳大利亚分行零售与机构业务部门",
        "AVeryLongInternalBusinessUnitNameWithNoSpacesAtAll"]})
    c.server.req("POST", "/api/hunt/companies", {"name": "Commonwealth Bank Group", "different": True})


def applying(tab):
    # the tables arrive with the tracker's data: wait for them before a state reaches into DBV
    return then(key("Control+3"), click(f".hunt-tab[data-tab={tab}]"),
                lambda pg, c: pg.wait_for_function(f"() => typeof DBV !== 'undefined' && DBV.tables && DBV.tables['{tab}']"))


def open_platform(pg, c, sid="linkedin"):
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=platforms]")
    pg.click(f".dbv-view tr[data-id='{sid}'] .dbv-title")
    pg.wait_for_selector(f"#fill-sites[data-site='{sid}']")


def read_linkedin(c):
    c.server.inst.browser.headless, c.server.inst.browser.pace = True, 0
    assert c.server.req("POST", "/api/autofill/linkedin/current", FILL_NOW)[0] == 200


def linkedin_conflict(pg, c):
    pg.locator("[data-edit='basics|about']").click()
    pg.keyboard.type("Open to ML roles.")
    pg.locator(".fill-scroll").evaluate("e => e.focus()")      # out of the field: the window repaints it
    wait_until(lambda: c.server.req("GET", "/api/autofill/linkedin")[1]["local"]["basics"].get("about"), msg="typing saved")
    for _ in range(3):   # under load the site's reading can land before the window settled the edit: send it again
        c.data["n"] = c.data.get("n", 0) + 1
        now = {**FILL_NOW, "basics": {"headline": "Student at HCU", "about": f"Hello from LinkedIn {c.data['n']}."}}
        c.server.req("POST", "/api/autofill/linkedin/current", now)
        try:
            pg.wait_for_selector(".ff.conflict .ff-conflict", timeout=6000)
            return
        except Exception:  # noqa: BLE001
            continue


def linkedin_in_trouble(c):
    """LinkedIn read, then everything wrong at once: its route broken, a note from the last check, signed out, the
    browser crashed. Kept on the server, not written into the window: the reading's own event reached the window
    late on CI, reloaded the site's view from the server and drew it without the trouble (CI, 2026-12-01)."""
    read_linkedin(c)
    fill = c.server.inst.fill
    url = "https://www.linkedin.com/in/me/"
    lc = fill.load("linkedin").get("last_check") or {"at": time.time(), "mode": "route", "synced": True, "conflicts": 0}
    fill.save("linkedin", route={"pages": [{"url": url, "reads": ["basics"], "script": "async (h) => ({})"},
                                           {"url": url + "details/experience/", "reads": ["experience"], "script": "async (h) => ({})"}]},
              route_broken="the selector .pv-top-card no longer matches anything",
              last_check={**lc, "notes": [{"kind": "removed_there_changed_here", "label": "Graduate Teaching Assistant, School of Computing"}]},
              signed_out=True)
    b = c.server.inst.browser
    b.state, b.error = "error", "Microsoft Edge closed before DevTools answered (exit code 1)"


# ---- the plan (docs/PLAN.md): a long document, with versions
PLAN_DOC = """# 2026-11 到 2027-02：找到一份实习，一个很长很长的标题看它会不会好好换行而不是撑出去

## 现在的处境
- 时间：离春季实习招聘还有大约 **4 个月**，期间还有期末考试（11 月中）。
- 缺的是底子：算法题练得少，数学基础还要补。
- 一个没有空格的长链接 https://leetcode.cn/problem-list/2cktkvj/very-long-path-without-any-spaces-at-all-to-break-it

> 先补底子，再谈投递。

| 要过的关 | 现在 | 2 月前要到 | 备注 | 另一列 | 再一列 |
| --- | --- | --- | --- | --- | --- |
| 算法题 | 刚开始 | hot 100 中等题 30 分钟写出 | 每天一道，周日复盘 | 很长的一格内容很长的一格内容 | x |

---

## 这周
- [x] 选定方向：全栈 / AI 应用
- [ ] 每天 2 道 LeetCode（数组、双指针），做不出就看题解再默写一遍，第二天再做一次
- [ ] 读懂一个开源项目的数据库 schema

```
for (let i = 0; i < n; i++) { /* 一行很长的代码，看它在代码块里横向滚动而不是撑出页面 */ }
```

## 进展
- 2026-10-19 和 Claude 理了一遍处境，定下方向
"""


def plugin_records(c):
    """Two plugins on, records at their longest; the market at an address that refuses (nothing goes out)."""
    os.environ["RESUME_STUDIO_MARKET"] = "http://127.0.0.1:9/market.json"
    s = c.server
    for pid in ("civil-service", "phd-applications"):
        s.req("PUT", f"/api/plugins/{pid}", {"on": True})
    long_unit = "中华人民共和国某某部某某司局下属某某某某某某某某事业单位（含二级机构及派出机构）"
    for i, (title, exam, stage) in enumerate([
            ("综合管理岗（一级主任科员及以下）——统计数据处理与分析方向，需熟悉 Python、R、SQL 与抽样调查方法", "national", "registered"),
            ("信息技术岗", "selected", "watching"), ("数据分析岗", "institution", "written"), ("Data officer", "other", "dropped")]):
        st, _ = s.req("POST", "/api/plugins/civil-service/records/positions", {
            "title": title, "exam": exam, "stage": stage, "unit": long_unit if i == 0 else "江苏省委组织部", "region": "南京",
            "code": "300110001001" + str(i), "quota": 2 + i, "apply_by": f"2026-1{i % 2}-2{i}", "written": "2026-11-29",
            "notice": "https://bm.scs.gov.cn/pp/gkweb/core/web/ui/business/home/gkhome.html?very=long&query=" + "x" * 80,
            "requirements": "硕士研究生及以上；" + "统计学类、计算机科学与技术类、数学类、应用经济学类；" * 6})
        assert st == 200


def phd_records(c):
    """PhD applications as linked tables (2026-11-12): a university with a long name, programmes, supervisors and a
    referee linked to them, so relation chips, a record's backlinks and the picker meet long text."""
    plugin_records(c)
    s = c.server
    add = lambda col, f: s.req("POST", f"/api/plugins/phd-applications/records/{col}", f)[1]["id"]
    long_uni = "Eidgenössische Technische Hochschule Zürich (ETH Zürich) — Department of Computer Science"
    uni = add("universities", {"title": long_uni, "country": "Switzerland", "city": "Zürich", "shortlist": "applying"})
    anu = add("universities", {"title": "Australian National University", "country": "Australia", "shortlist": "considering"})
    sup = [add("supervisors", {"title": n, "university": u, "contact": "emailed", "first_email": "2026-11-02"})
           for n, u in (("Prof. Maximilian Alexander von Hohenzollern-Sigmaringen", uni), ("Dr. Lin", anu))]
    progs = [add("programs", {"title": t, "university": u, "supervisors": sup, "stage": st, "apply_by": d})
             for t, u, st, d in (("Doctoral position in trustworthy multi-agent systems for large language models", uni, "preparing", "2026-12-15"),
                                 ("PhD in Computer Science (RTP scholarship round 2)", anu, "researching", "2027-03-31"))]
    add("referees", {"title": "Prof. Wang", "programs": progs, "stage": "asked"})


def phd_one_programme(c):
    """A programme and no universities yet: its university picker says how to add one."""
    plugin_records(c)
    c.server.req("POST", "/api/plugins/phd-applications/records/programs", {"title": "PhD in Computer Science"})


def plugin_ws(pid="civil-service", collection="positions"):
    """A plugin's own workspace (a button in the top bar), at one of its tables."""
    tab = f"p.{pid}.{collection}"
    return then(lambda pg, c: pg.wait_for_function(f"() => wsPlugin('p.{pid}')"), js(f"() => setWorkspace('p.{pid}')"),
                lambda pg, c: pg.wait_for_function(f"() => typeof DBV !== 'undefined' && DBV.tables && DBV.tables['{tab}']"))


def plan_versions(c):
    st = c.server.req("GET", "/api/plan")[1]
    st = c.server.req("PUT", "/api/plan", {"text": PLAN_DOC, "why": "第一次盘点：定下全栈 / AI 应用方向", "base": st["digest"]})[1]
    c.server.req("PUT", "/api/plan", {"text": PLAN_DOC.replace("每天 2 道", "每天 1 道"),
                                       "why": "期末周，每天两道太多，先减到一道；这条原因写得很长，看版本列表里会不会好好换行", "base": st["digest"]})


LONG_FAIL = "HTTP 500: C:/Users/someone/Documents/" + "a-very-long-folder-name/" * 8 + "plan.md"


def plan(pg, c):
    pg.keyboard.press("Control+4")
    pg.wait_for_selector("#planspace .plan-empty:not(.loading), #planspace .plan-doc", timeout=20000)


def interviews(pg, c):
    pg.keyboard.press("Control+5")
    pg.wait_for_selector("#interviewspace .iv-list", timeout=20000)


LONG_ROLE = "Senior Machine Learning Infrastructure Engineer, Large Language Model Training and Evaluation Platform"


def iv_data(c):
    """An application with a long company and role, its interview with long questions in every category, the entries'
    own questions (add_mock), and an application deleted after its interview was made."""
    h = c.server.inst.hunt
    co = h.add_company({"name": "北京星河智能科技有限公司（Galaxy Intelligence Technology Co., Ltd.）"})
    a = h.add_application(co["id"], {"role": LONG_ROLE, "jd": "负责大模型训练与评测平台的设计与开发。" * 12})
    h.add_booked(a["id"], {"kind": "round1", "at": "2026-03-02T10:00"})
    h.add_booked(a["id"], {"kind": "round2", "at": "2099-03-18T14:00"})
    iid = c.server.req("POST", "/api/interviews", {"app": a["id"]})[1]["id"]
    long_q = "请详细讲讲你在多阶段 AI Agent 流水线里是如何设计每个阶段的输入输出格式、失败重试和人工复核的，以及为什么不用一个长 prompt 一次完成"
    qs = [{"cat": "intro", "q": "请做一个一分钟的自我介绍。", "a": "我是……" * 40, "status": "ready"},
          {"cat": "tech", "q": long_q, "a": "", "status": "weak",
           "follow_ups": [{"q": "失败重试会不会导致重复写入？怎么保证幂等？", "a": "【待补充：一个具体例子】",
                           "follow_ups": [{"q": "https://example.com/a/very/long/url/without/any/spaces/in/it/at/all/to/test/wrapping", "a": ""}]}]},
          {"cat": "behavior", "q": "讲一次你和队友意见不一致的经历。", "a": ""},
          {"cat": "company", "q": "为什么选择我们？", "a": "", "status": "ready"},
          {"cat": "reverse", "q": "团队现在最大的技术挑战是什么？", "a": ""}]
    c.server.inst.studio.interviews.add(iid, qs)
    ivs = c.server.inst.studio.interviews
    fb = "开头先讲结论，再讲一个带数字的例子：例如把失败重试做成幂等写入后，重复数据从 3% 降到 0。" * 2
    c.data["iv_mock"] = ivs.add_session(iid, {"items": [
        {"q": long_q, "a": "我们把每个阶段都拆开了，然后……" * 6, "ref": "1", "score": 2, "feedback": fb},
        {"q": "请做一个一分钟的自我介绍。", "a": "我是……", "ref": "0", "score": 5, "feedback": "简洁有力。"},
        {"q": "https://example.com/a/very/long/url/without/any/spaces/in/it/at/all/to/test/wrapping", "a": "", "score": 3}],
        "score": 64, "summary": "**整体**：基础扎实，但量化不足。\n\n1. 每个回答先给结论\n2. 补充数据\n3. 准备失败案例"})["id"]
    c.data["iv_real"] = ivs.add_session(iid, {"kind": "real", "round": "一面", "at": "2026-03-02T10:00", "notes": "面试官很关注工程细节。" * 5,
        "items": [{"q": long_q, "a": "讲了重试和人工复核", "went": "poor", "ref": "1", "feedback": fb},
                  {"q": "你最大的缺点是什么？", "a": "", "went": "good"}], "summary": "本轮侧重系统设计。"})["id"]
    ivs.edit(iid, [1], {"asked": ["一面"]})
    gone = h.add_application(co["id"], {"role": "已撤回的岗位"})
    c.data["iv_gone"] = c.server.req("POST", "/api/interviews", {"app": gone["id"]})[1]["id"]
    h.delete_application(gone["id"])
    c.data["iv"] = iid
    add_mock(c.server)


def iv_open(pick=None, sel=None, hidden=False, tab="bank", rec=None, going=False):
    """The interview `pick` (a key of c.data, else the general one), on its `tab`, with the question `sel` ({src, path})
    or the record `rec` (a key of c.data) open; `going`: a mock interview under way."""
    def run(pg, c):
        interviews(pg, c)
        iid = c.data.get(pick, "G") if pick else "G"
        pg.evaluate("""([iid, sel, hidden, tab, rec, going]) => { ivPick(iid); ivSetTab(tab); IV.sel = sel; IV.rec = rec; IV.hidden = hidden;
            IV.mock = going ? { iid, before: 99 } : null; return loadInterviews(); }""", [iid, sel, hidden, tab, c.data.get(rec) if rec else None, going])
        pg.wait_for_selector(f"#iv-pick[data-value='{iid}']", timeout=WAIT_MS)
    return run


def site_with_fields(c):
    """A careers site's personal part: a field answered by wording, one by a rule, one for the site only, one with
    no answer, one with a long wording."""
    form = {"籍贯": "", "大学生英语四级是否≥425分？": "", "备注": "无", "外语考试（第1行）· 听说能力": "", "姓名": "Alex",
            "请说明您在校期间参与过的与所申请岗位相关的科研项目、竞赛经历或社会实践（不少于两百字）": ""}
    c.server.req("POST", "/api/autofill/linkedin/current", {"url": "https://www.linkedin.com/in/alex/", "basics": {"headline": "", "about": ""},
                                                            "items": [], "skills": [], "form": form})
    c.server.req("PUT", "/api/autofill/linkedin/form-map", {"label": "大学生英语四级是否≥425分？", "to": "cet4",
                                                            "rule": {"op": ">=", "than": "425", "yes": "是", "no": "否"}})
    c.server.req("PUT", "/api/autofill/linkedin/form-map", {"label": "备注", "value": "无"})


STATES = [
    # ---- Resume: applicant information (the fields careers sites ask beyond the resume)
    State("resume, applicant information", then(js("() => openPersonalInfo()"), wait("[data-fact=cet4]")), ["#editor .fx-date", "#editor .fx-card"]),
    State("resume, applicant information, a date being picked",
          then(js("() => openPersonalInfo()"), wait("#fact-birth_date"), click("#fact-birth_date")), [".date-pop .dp-d"]),
    # ---- Resume: supporting documents (证明材料); the sample data has none, so the page says so with the way to add
    State("resume, supporting documents, none yet", then(js("() => select('materials')"), wait("#editor .mt-empty")),
          ["#editor .mt-head #mt-add", "#editor .card.mt-empty"]),
    # ---- Resume: the document, its rail and the panes around it
    State("resume, ALL", nothing, ["#library .lib-hint", "#editor .doc-card", "#editor .doc-empty"]),   # the sample has no Experience
    State("resume, a subset", lambda pg, c: choose(pg, "#subset-select", "RES-TECH-EN"), ["#library .lib-hint.job"]),
    # on a card with a long name: the strip's 大纲 beside it was squeezed to a character a line (2026-12-15)
    State("resume, outline folded", then(lambda pg, c: open_entry(pg, "EXP-002"), js("() => setOutline(false)")),
          [".outline-strip .os-here:not(:empty)"], prepare=long_entry),
    State("resume, outline popover", then(js("() => setOutline(false)"), click(".outline-strip")), [".outline-pop"]),
    State("resume, no preview", js("() => setPreview(false)"), ["#editor .preview-toggle"]),
    State("resume, only the document", js("() => { setChatPane(false); setPreview(false); setOutline(false); }"), [".outline-strip"]),
    State("resume, progress in several projects", evidence({"EXP-002": "changed", "EXP-003": "changed", "EXP-006": "changed"}),
          ["#library .lib-update .btn"]),
    State("resume, progress in one project, a folder gone", evidence({"EXP-002": "changed", "EXP-003": "missing"}),
          ["#library .lib-update .btn", "#library .e-dot.bad"]),
    State("resume, a card with its facts open", lambda pg, c: (open_entry(pg, "EXP-002"), open_facts(pg)), ["#evidence .ev-empty"]),
    # the card's own flag on its folded facts (2026-10-31: "new progress" broke onto two lines there); the facts are
    # open by default (2026-11-15) and the flag shows only folded, so these states fold them first
    State("resume, a card whose project has new progress",
          lambda pg, c: (open_entry(pg, "EXP-002"), evidence({"EXP-002": "changed"})(pg, c), js("() => paintEvidence()")(pg, c),
                         click("#active .fact-fold > summary")(pg, c)),
          ["#active .ff-flag .chip.new"]),
    State("resume, a card whose project folder is gone",
          lambda pg, c: (open_entry(pg, "EXP-002"), evidence({"EXP-002": "missing"})(pg, c), js("() => paintEvidence()")(pg, c),
                         click("#active .fact-fold > summary")(pg, c)),
          ["#active .ff-flag .chip.bad"]),
    State("resume, a subset with a long name, a card that isn't in it, unfolded",
          then(lambda pg, c: choose(pg, "#subset-select", "RES-TECH-EN"), click(".doc-fold .df-title >> nth=0"),
               wait(".doc-card .ed-head .chip"), js("() => document.querySelector('.ed-head .chip').scrollIntoView({block: 'center'})")),
          [".doc-card .ed-head .chip"], prepare=long_subset_name),
    State("resume, a card's interview questions", lambda pg, c: open_entry(pg, "EXP-002"), ["#active .iv-row-link .iv-open"],
          prepare=lambda c: add_mock(c.server)),
    State("resume, a card's conflict", conflict, ["#active .banner.warn"]),
    State("resume, a card deleted elsewhere with typing in it",
          then(lambda pg, c: open_entry(pg, "EXP-002"), js("""() => { const ed = [...ui.eds.values()].find((x) => x.kind === 'entry' && x.id === 'EXP-002');
            ed.draft.title = { zh: '超长标题'.repeat(30), en: 'VeryLongTitleWithNoSpaces'.repeat(8) }; ed.dirty = true; ed.gone = { at: 1, refs: {} }; paintDocument(); }""")),
          [".banner.warn.gone-item", ".gone-item .banner-acts"]),
    # a skills line: its chips (one struck through, no entry in this subset uses it) and the levels bar above the section
    State("resume, a skills line with its levels bar",
          then(lambda pg, c: choose(pg, "#subset-select", "RES-TECH-EN"), lambda pg, c: open_entry(pg, "EXP-005"), wait(".skx-strip[data-sec=skills]")),
          ["#editor .skx-strip", "#active .skx-chip"]),
    # typing a skill: the catalog's skills that match, each with its level and how many entries use it, then "Create …"
    State("resume, a skill being typed, the matches listed",
          then(lambda pg, c: open_entry(pg, "EXP-005"), click("#active .skx-input"), lambda pg, c: pg.keyboard.type("py"),
               wait(".skx-suggest:not([hidden]) .lb-opt")),
          [".skx-suggest .lb-opt", ".skx-suggest .skx-make"]),
    State("resume, long titles", lambda pg, c: open_entry(pg, "EXP-002"), ["#active"], prepare=long_entry),
    State("resume, line chips and issues", then(lambda pg, c: open_entry(pg, "EXP-002"), wait("#bullets .line-chip.long")),
          ["#issues .issue.warn"], prepare=lambda c: add_long_bullet(c.server)),
    # one record per country: a citizen's, a work visa with a long name and rough dates, a student visa
    State("resume, the profile's where you can work", show_work,
          ["[data-key='work-rights'] .wr-row[data-status=work] .wr-dates .wr-rough", "[data-key='work-rights'] .wr-row[data-status=citizen] .wr-country",
           "[data-key='work-rights'] .wr-row[data-status=work] .wr-visa"], prepare=work_status),
    # the visas of the record's country and status: the government's name, in Chinese over the name Chinese speakers use
    State("resume, the profile's visa list open", then(show_work, click("[data-key='work-rights'] .wr-row[data-status=work] .wr-visa"),
          wait(".sel-search .sel-search-list .lb-opt")), [".sel-search .sel-search-in", ".sel-search .lb-opt .lb-label"], prepare=work_status),
    State("resume, the data file's warnings", nothing, ["#library .warnings"], prepare=broken_subset),
    State("resume, an empty library", nothing, ["#library .empty", "#editor .doc-empty-lib"], prepare=empty_library),
    State("resume, sections & settings", js("() => select('sections')"), ["#editor .is-page"]),
    State("resume, subset settings", js("() => select('subset', 'RES-TECH-EN')"), ["#editor .is-page"]),
    State("resume, versions", js("() => select('versions', 'RES-TECH-EN')"), ["#editor .is-page"], prepare=keep_version),
    State("resume, versions that went out to roles, one previewed",
          then(js("async () => { await switchSubset('RES-TECH-EN'); await select('versions', 'RES-TECH-EN'); }"), wait(".vrow .vsent .role-chip"), click(".vrow[data-n='1'] .vline .btn.sm"),
               wait("#viewing:not(.hidden)")),
          ["#editor .vrow .vsent .role-chip", "#viewing:not(.hidden)"],
          prepare=lambda c: (companies(c), c.server.req("POST", "/api/hunt/companies/C1/sent"), c.server.req("POST", "/api/hunt/companies/C2/sent"))),
    State("resume, a deleted subset's versions", js("() => select('versions', 'RES-TECH-EN')"), ["#editor .banner.info"],
          prepare=lambda c: (keep_version(c), c.server.req("DELETE", "/api/subsets/RES-TECH-EN"))),
    State("resume, the layout panel", click("#layout-toggle"), ["#layout-panel:not(.hidden)"]),
    *[State(f"settings, {at}", then(js(f"() => openSettings('{at}')"), wait(f".settings-main[data-page={at}]")), [f".settings-main {part}"])
      for at, part in (("look", ".lk-grid"), ("apply", "#daily-scan"), ("data", ".st-rows dd"))],
    State("settings, largest text", js("() => { paintLook({ text: 'lg', look: 'things' }); openSettings('look'); }"), [".settings-main .lk-grid"]),
    # the other states wear the first style; these wear each of the rest, one of them with the largest text
    *[State(f"{ws}, in the style {look}", then(js(f"() => {{ paintLook({{ look: '{look}', text: '{text}' }}); setWorkspace('{ws}'); }}"), wait(shown)), [shown],
            prepare=companies)
      for look, text in (("linear", "md"), ("pi", "md"), ("things", "lg"), ("studio", "md"))
      for ws, shown in (("resume", ".entry"), ("fill", "#fillspace .dbv"))],
    # ---- the chat
    State("chat, a reply with steps", then(say("帮我看看这一条"), wait(".msg-ai .md strong")), ["#chat-log .msg-ai"]),
    State("chat, an error", then(say("FAIL 试试"), wait(".msg-error")), ["#chat-log .msg-error"]),
    State("chat, asks permission", then(say("PERM 写个文件"), wait(".ask.ask-perm.pending")), [".ask.ask-perm"]),
    State("chat, asks a question", then(say("QUESTION 颜色"), wait(".ask.ask-q.pending")), [".ask.ask-q"]),
    State("chat, proposes a plan", then(say("PLAN 改一下"), wait(".ask.ask-plan.pending")), [".ask.ask-plan"]),
    # every block kind with over-long content, every row opened: diffs, a long command and its output, a subagent's
    # steps, a table, a code block with its copy bar, a long bare link
    State("chat, every block opened", then(say("SHOWCASE"), wait(".msg-ai .code-block"), js("() => new Promise((ok) => { const t = setInterval(() => { if (!ui.chat.running) { clearInterval(t); setTimeout(ok, 300); } }, 50); })"),
                                         js("() => document.querySelectorAll('#chat-log details').forEach((d) => { d.open = true; })")),
          ["#chat-log .trow-diff", "#chat-log .trow-cmd", "#chat-log .trow-steps", "#chat-log .code-block", "#chat-log .ai-tools"]),
    # steps folding into a group while the reply runs: the summary wraps, the step under way sits on its own line
    State("chat, a group of steps running", then(wait("#chat-log"), js("""() => {
            const long = "E:/Forge/resume-studio/.cache/a-very-long-folder-name-for-testing/another-very-long-folder-name/file.yaml";
            ui.chat.running = true;
            ui.chat.live = { started_at: Date.now() / 1000, blocks: [
              { type: "tool", id: "g1", name: "Read", hint: long, status: "done", result: "x", input: {} },
              { type: "tool", id: "g2", name: "Edit", hint: long, status: "error", result: "no match", input: { edits: [{ old: "a", new: "b" + String.fromCharCode(10) + "c"}] } },
              { type: "tool", id: "g3", name: "WebFetch", hint: "https://www.example.com/" + "a".repeat(120), status: "done", result: "y", input: {} },
              { type: "tool", id: "g4", name: "Bash", hint: "python scripts/check.py " + "--flag ".repeat(30), status: "running", result: "", input: { command: "python" } }] };
            renderChat(); }""")),
          ["#chat-log .tool-group .tg-now"]),
    State("chat, tasks and a queue", then(say("TASKS SLOW"), wait("#chat-tasks:not(.hidden)"), say("排队的一条"),
                                          wait("#chat-queue:not(.hidden)")), ["#chat-tasks", "#chat-queue"]),
    # the message box's own menus, with everything they can say
    State("chat, the agent menu", then(wait("#chat-input"), lambda pg, c: pg.wait_for_function("() => ui.started && ui.claude && ui.claude.info"), js("""() => {
            ui.claude.agents = agentList().map((a) => a.id === "pi" ? { ...a, installed: false } : a.id === "qwen" ? { ...a, signed_in: false } : a);
            renderPickers(); openAgentMenu(); }""")), [".float.picker .pk-tag", ".float.picker .pk-more"]),
    State("chat, the model and effort menu", then(wait("#chat-input"), lambda pg, c: pg.wait_for_function("() => ui.started && ui.claude && ui.claude.info"),
                                                  js("() => openModelMenu()")), [".float.picker .pk-step"]),
    State("chat, the permission modes from the model menu", then(wait("#chat-input"), lambda pg, c: pg.wait_for_function("() => ui.started && ui.claude && ui.claude.info"), 
                                                                 js("() => { openModelMenu(); document.querySelector('.pk-go').click(); }")), [".float.picker .pk-back", ".float.picker .pk-desc"]),
    State("chat, context and usage", then(wait("#chat-input"), lambda pg, c: pg.wait_for_function("() => ui.started && ui.claude && ui.claude.info"), js("""() => {
            const now = Date.now() / 1000;
            ui.claude = { ...ui.claude, info: { ...ui.claude.info, account: { plan: 'Claude Max 20x', email: 'a.rather.long.name@students.example.edu' } },
              limits: { windows: { five_hour: { utilization: 0.42, resetsAt: now + 7200 }, seven_day: { utilization: 0.93, resetsAt: now + 300000 } } } };
            ui.chat.meta = { ...(ui.chat.meta || {}), context: { used: 160000, window: 1000000, for: (ui.chat.meta || {}).model_choice ?? null,
              parts: [["System prompt", 6561, "used"], ["System tools", 22036, "used"], ["MCP tools", 18000, "used"], ["Custom agents", 420, "used"], ["Memory files", 18628, "used"],
                ["Skills", 2395, "used"], ["Messages", 91960, "used"], ["System tools (deferred)", 20365, "deferred"], ["Autocompact buffer", 33000, "buffer"], ["Free space", 807000, "free"]]
                .map(([name, tokens, kind]) => ({ name, tokens, kind })) } };
            openContextPanel(); }""")), [".float.cx-pop .cx-part", ".float.cx-pop .cx-foot"]),
    State("chat, its actions", then(say("你好"), wait("#chat-more:not([disabled])"), lambda pg, c: pg.click("#chat-more")), [".float.menu .menu-item.danger"]),
    State("chat, a long list searched", then(wait("#chat-input"), lambda pg, c: pg.wait_for_function("() => ui.started"), js("""() => {
            ui.chat.list = Array.from({ length: 12 }, (_, i) => ({ id: "z" + i, title: "第 " + i + " 段对话，" + "名称较长时完整换行显示".repeat(3), updated: Date.now() / 1000 - 9e5 * i, session_id: "x", agent: i % 2 ? "codex" : "claude" }));
            renderChatSelect(); document.querySelector("#chat-select").click(); }""")), [".sel-search-list .lb-hint"]),
    State("chat, scrolled up in a long one", then(wait("#chat-input"), lambda pg, c: pg.wait_for_function("() => ui.started"), js("""() => {
            ui.chat.messages = Array.from({ length: 30 }, (_, i) => i % 2 ? { role: "assistant", blocks: [{ type: "text", text: "回复内容。".repeat(40) }] } : { role: "user", text: "问题 " + i, files: [] });
            renderChat(); document.querySelector("#chat-log").scrollTop = 200; }"""), wait("#chat-end:not(.hidden)")), ["#chat-end"]),
    # the agent picker in Settings with one agent not installed (its npm command) and one
    # signed out (how to sign in)
    State("settings, the agent picker", then(js("""async () => {
            // the agents load once the window is on screen (app.js onScreen), a moment after the page
            while (!(ui.claude && ui.claude.agents)) await new Promise((r) => setTimeout(r, 50));
            ui.claude.agents = ui.claude.agents.map((a) => a.id === "pi" ? { ...a, installed: false } : a.id === "qwen" ? { ...a, signed_in: false } : a);
            openSettings("ai"); }"""), wait("#agent-settings .chip.warn")),
          ["#agent-settings .chip.warn", "#ai-new-chat .set-switch"]),
    # a chat on Codex whose sign-in ran out: the reply says how to sign in again
    # (after startup: a chat loaded by startup once replaced these messages under load, 2026-11-12)
    State("chat, another agent signed out", then(wait("#chat-input"), lambda pg, c: pg.wait_for_function("() => ui.started"), js("""async () => {
            await pickAgent(agentOf("codex"));
            ui.claude.agents = ui.claude.agents.map((a) => a.id === "codex" ? { ...a, signed_in: false } : a);
            ui.chat.messages = [{ role: "user", text: "你好", files: [] }, { role: "assistant", blocks: [], error: "Not logged in. Run codex login." }];
            renderChat(); renderPickers(); }"""), wait(".msg-help")),
          ["#chat-log .msg-help"]),
    # every kind of step a reply shows, opened, with names and output too long for the pane (a URL as a tool's
    # name, four browser actions in one card): each stays inside the pane and reads top to bottom
    State("chat, long steps opened", then(wait("#chat-log"), lambda pg, c: pg.wait_for_function("() => ui.started"), js("""() => {
            const url = "https://cxmt.zhiye.com/campus-recruitment/metax-tech/58123/jobs?page=1&size=100&verylongparameter=abcdefghijklmnopqrstuvwxyz";
            const res = "ok: 长鑫存储技术有限公司 – " + url + "\\n" + "x".repeat(300);
            ui.chat.messages = [{ role: "user", text: "看看 " + url, files: [] }, { role: "assistant", blocks: [
              { type: "tool", name: url, status: "done", hint: "Get-Content " + url, result: res },
              { type: "tool", name: "Bash", status: "done", input: { browser: [{ cmd: "open", url }, { cmd: "text" },
                { cmd: "open", url: "https://cxmt.zhiye.com/social/jobs" }, { cmd: "type", ref: "e1", text: "长".repeat(100) }] }, result: res },
              { type: "text", text: "Done." }] }];
            renderChat(); document.querySelectorAll("#chat-log details").forEach((d) => { d.open = true; }); }""")),
          ["#chat-log .tool.bstep[open] .step-list", "#chat-log .tool[open] pre"]),
    # ---- Job search
    State("job search, not connected", key("Control+2"), ["#jobspace .connect"]),
    State("job search, git and Node missing", then(key("Control+2"), wait("#jobspace .connect"),
                                                    # the status the page loads on its own lands first, then is overridden
                                                    lambda pg, c: pg.wait_for_timeout(800),
                                                    js("() => { J.data.status.git = false; J.data.status.node = false; renderJobs(); }")),
          ["#jobspace .note-bar.warn"]),
    State("job search, its interface with warnings", then(lambda pg, c: open_job_search(pg), JOBS_TROUBLE),
          ["#jobspace .js-banners .jobs-banner"], needs=("connected",)),
    State("job search, evaluate a posting", then(lambda pg, c: open_job_search(pg), click("#evaluate-btn")), [".eval-float"],
          needs=("connected",)),
    # ---- Applying
    State("applying, no applications", applying("apps"), ["#fillspace .hunt-empty"]),
    State("applying, progress", applying("apps"), [".htable tbody tr"], prepare=companies),
    State("applying, companies", applying("companies"), [".htable tbody tr"], prepare=companies),
    State("applying, a company's page", then(applying("companies"), click(".dbv-title >> nth=0")), [".hunt-wrap.is-page"],
          prepare=companies),
    State("applying, a company's page with its 网申 profile copied", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title"),
          lambda pg, c: (pg.wait_for_selector("#company-profile-open"), pg.evaluate("() => document.querySelector('#company-profile').scrollIntoView({block: 'center'})"))),
          ["#company-profile .co-profile", "#company-profile-open"], prepare=company_profiles),
    State("applying, a company's 网申 profile copy", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title"),
          click("#company-profile-open"), wait(".fill-card.fill-sync")), [".fill-head h1", ".fill-card.fill-sync", ".hunt-back", ".fill-compare"],
          prepare=company_profiles),
    State("applying, a 网申 profile copy that starts from another company's", then(applying("companies"), click(".dbv-view tr[data-id='C2'] .dbv-title"),
          click("#company-profile-open"), wait(".fill-card.fill-start")), [".fill-head .fh-text p.muted", ".fill-card.fill-start"],
          prepare=company_profiles),
    State("applying, a company that may be on the list already",
          then(applying("companies"), click("#hunt-new-company"), lambda pg, c: pg.fill("#fm-name", "Atlassian Pty Ltd"),
               click(".modal .btn.primary"), wait(".modal .fm-notice-hint")),
          [".modal .fm-notice-slot .fm-notice", ".modal .fm-notice-hint"], prepare=companies),
    State("applying, an application's page", then(applying("apps"), click(".dbv-title >> nth=0")), ["#app-status"],
          prepare=companies),
    # the booking row's date and time: the app's own panels, never the system's (2026-12-17)
    State("applying, an event's date being picked", then(applying("apps"), click(".dbv-title >> nth=0"), click("#app-add-booked"),
          click(".bk-new .bk-day")), [".date-pop .dp-d"], prepare=companies),
    State("applying, an event's time being picked", then(applying("apps"), click(".dbv-title >> nth=0"), click("#app-add-booked"),
          click(".bk-new .bk-time")), [".time-pop .tp-t", ".time-pop .tp-type"], prepare=companies),
    # 2026-12-22: industries as chips and strength as points, in the table, on the page, and their pickers and dialog
    State("applying, companies with industries and strength", then(applying("companies"), wait(".str-lines"), wait(".ind-chips")),
          [".str-lines dd", ".ind-chips .state-chip"], prepare=strong_companies),
    State("applying, a company's strength", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title"), wait(".str-grid")),
          [".str-tile .str-v", "[data-point=standing] .str-v"], prepare=strong_companies),
    State("applying, a company's industries being picked",
          then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title"), click("#company-industries button"), wait(".dbv-pop .lb-opt.on")),
          [".dbv-pop .sel-search-in", ".dbv-pop .lb-opt"], prepare=strong_companies),
    State("applying, a company's revenue being edited",
          then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title"), click("[data-point=revenue] .str-edit"), wait(".modal")),
          [".modal input"], prepare=strong_companies),
    # the employer directory: its filters, a row already on the list, eligibility notes (long English), and no match
    State("applying, the employer directory",
          then(applying("companies"), click("#hunt-directory"), wait("#dir-list [role=list] .dir-row"),
               lambda pg, c: pg.fill("#dir-search", "Commonwealth"), wait("#dir-list .dir-added"), wait(".dir-notes")),
          ["#dir-list .dir-added", ".dir-notes", "#dir-careers", "#dir-count"], prepare=directory_added),
    # 2026-12-16: the toolbar with the 仅显示未添加 toggle on, and the dialog asking whether a close name is a company
    # on the list (long other names, two companies)
    State("applying, the employer directory, only the ones not added",
          then(applying("companies"), click("#hunt-directory"), wait("#dir-list [role=list] .dir-row"),
               lambda pg, c: pg.fill("#dir-search", "Commonwealth"), wait("#dir-list .dir-added"), click("#dir-unadded"),
               lambda pg, c: pg.wait_for_function("() => DIR.unadded && DIR.data && !document.querySelector('#dir-list .dir-added')")),
          ["#dir-unadded", "#dir-count"], prepare=directory_added),
    State("applying, the employer directory, a close name asked about",
          then(applying("companies"), click("#hunt-directory"), wait("#dir-list [role=list] .dir-row"),
               lambda pg, c: pg.fill("#dir-search", "Commonwealth Bank"),
               lambda pg, c: pg.wait_for_function("() => DIR.rows.length && DIR.rows[0].name === 'Commonwealth Bank'"),
               click("#dir-list .dir-add >> nth=0"), wait(".same-modal .same-pick")),
          [".same-modal .same-pick", ".same-modal .same-meta", ".same-modal .acts"], prepare=directory_close),
    State("applying, the employer directory with no match",
          then(applying("companies"), click("#hunt-directory"), wait("#dir-list"),
               lambda pg, c: pg.fill("#dir-search", "zzqqxx-no-such-employer"), wait("#dir-none")),
          ["#dir-none"]),
    State("applying, a recruiting system offered to report", then(applying("companies"), wait("#hunt-report")),
          ["#hunt-report", "#hunt-report-open", "#hunt-report-ignore"], prepare=systems_to_report),
    State("applying, the report to the developer", then(applying("companies"), wait("#hunt-report"), click("#hunt-report-open"),
                                                       wait(".modal .report-text")),
          [".modal .report-text", ".modal #report-copy", ".modal .report-alt .muted"], prepare=systems_to_report),
    State("applying, what the AI changed, nothing yet", then(applying("companies"), click("#hunt-history"), wait(".hist-modal .hist-empty")),
          [".hist-modal .hist-empty"], prepare=companies),
    State("applying, what the AI changed, long changes, one undone",
          then(applying("companies"), click("#hunt-history"), wait(".hist-modal .hist-row"),
               js("() => document.querySelectorAll('.hist-diff').forEach((d) => { d.open = true; })")),
          [".hist-row .hist-field .hist-before", ".hist-row .hist-after", ".hist-row.is-undone .hist-done", ".hist-before.is-blank",
           ".hist-row .hist-act"], prepare=ai_changes),
    State("applying, companies filled in, with today's changes", applying("companies"),
          [".htable .co-logo img", ".htable .role-chip.open-chip", ".scan-news .news-row", ".scan-news .note-bar"], prepare=filled_companies),
    State("applying, picked for you, no tracks yet", picked, [".trk-empty .trk-ex-list", ".trk-empty .trk-empty-do", ".trk-empty .trk-empty-hint"], prepare=no_tracks),
    State("applying, picked for you, two tracks, one company read in part", picked,
          [".picked-row .trk-tag", ".trk-segs .trk-seg.on", ".picked-tools ~ .note-bar.warn", "#picked-no-subset"], prepare=picked_roles),
    State("applying, picked for you, ranked by fit, some descriptions not read", picked,
          [".picked-row .pk-fit.hi", ".picked-row .pk-fit.lo", "#picked-sort", "#picked-unread", "#picked-read"], prepare=picked_ranked),
    State("applying, picked for you, job descriptions being read and scored", picked,
          ["#picked-reading .spin", "#picked-reading .nb-text", "#picked-stop"], prepare=picked_reading),
    State("applying, editing tracks",then(picked, click("#picked-edit-tracks"), wait(".trk-modal .trk-row")),
          [".trk-modal .trk-row .trk-kw", ".trk-modal .trk-subset", ".trk-modal .trk-more"], prepare=picked_roles),
    State("applying, editing tracks for some kinds of company only", then(picked, click("#picked-edit-tracks"), wait(".trk-modal .trk-row")),
          [".trk-modal .trk-nats .trk-nat.on", ".trk-modal .trk-nat-any:not([hidden])"], prepare=tracks_by_nature),
    State("applying, a company that takes citizens only", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title")),
          ["#company-short-of", "#company-nature-pick"], prepare=work_status),
    State("applying, picked for you, an employer that takes citizens only", picked, [".picked-row .pk-short"], prepare=work_status),
    State("applying, editing tracks with the profile's countries", then(picked, click("#picked-edit-tracks"), wait(".trk-modal .trk-row"),
                                                                       click(".trk-modal .trk-nat-more >> nth=0")),
          [".trk-modal .trk-nat-group .trk-nat-country", ".trk-modal .trk-nat-more[aria-expanded=true]"], prepare=work_in_australia),
    State("applying, companies, one with its nature", applying("companies"), [".htable td[data-key='nature'] .state-chip"],
          prepare=tracks_by_nature),
    # a company's nature picked from its list: a group for each country in the profile, then every country's kinds
    State("applying, a company's nature list open", then(applying("companies"), click(".dbv-view tr[data-id='C1'] td[data-key='nature']"),
          wait(".dbv-options .lb-group")), [".dbv-options .lb-group", ".dbv-options .lb-opt"], prepare=work_status),
    State("applying, a company whose nature isn't filled in", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title")),
          ["#company-nature-unknown", "#company-nature-pick"], prepare=tracks_by_nature),
    State("applying, a company's open roles", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title")),
          [".post-list .post-row", ".co-sites .co-site-edit .co-site-input", ".post-row .new-chip"], prepare=filled_companies),
    State("applying, a company's open roles, folded", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title"),
          click("section.card:has(#company-scan) .card-fold")), ["section.card.folded #company-scan", "section.card.folded .card-n"],
          prepare=filled_companies),
    State("applying, a company's open roles, one added", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title")),
          [".post-row .pr-added"], prepare=read_failed),
    # its fit: the rules' score with the skills found and missing, then the AI's reading (2026-11-14)
    State("applying, a role's fit", then(applying("apps"), click(".dbv-view tr[data-id='A1'] .dbv-title"),
          lambda pg, c: (pg.wait_for_selector("#app-fit-ai"), pg.evaluate("() => document.querySelector('#app-fit-ai').scrollIntoView({block: 'center'})"))),
          ["#app-fit-rules .af-chip", "#app-fit-ai .af-why", "#app-fit-ai .af-chip"], prepare=role_with_fit),
    State("applying, roles with their fit", applying("apps"), [".htable td[data-key='fit'] .c-fit"], prepare=role_with_fit),
    State("applying, a role whose page didn't read", then(applying("apps"), click(".dbv-view tr[data-id='A4'] .dbv-title"),
          lambda pg, c: (pg.wait_for_selector(".note-bar.warn #app-read, #app-read"), pg.evaluate("() => document.querySelector('#app-read').scrollIntoView({block: 'center'})"))), ["section.card .note-bar.warn", "#app-read"], prepare=read_failed),
    State("applying, a company whose scan failed", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title")),
          [".card-acts .fs-status.bad", ".note-bar.warn"], prepare=failed_scan),
    State("applying, companies with roles and a site no scan reads", applying("companies"),
          [".htable .role-chip.open-chip", ".htable .scan-gap", ".scan-news .note-bar"], prepare=sites_the_ai_tried),
    State("applying, a company with a site the AI tried and one it didn't", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title")),
          ["#company-no-route", ".co-sites .site-scan.warn", ".post-row"], prepare=sites_the_ai_tried),
    State("applying, a company's sites with who runs them and a site that lists no roles",
          then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title"),
               lambda pg, c: pg.wait_for_selector(".co-site-proof"),
               js("() => { const d = document.querySelector('.co-site-proof'); d.open = true; d.scrollIntoView({block: 'center'}); }")),
          [".co-site-whose.warn", ".co-site-whose.muted", ".co-site-proof-body button"], prepare=sites_with_proof),
    State("applying, a company whose scan read only some pages", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title")),
          [".card-acts .fs-status.warn", ".note-bar.warn", ".post-row"], prepare=scan_read_in_part),
    State("applying, a company whose scan read nothing off one site", then(applying("companies"), click(".dbv-view tr[data-id='C1'] .dbv-title")),
          ["#company-read-in-part", ".co-sites .site-missed"], prepare=a_site_read_nothing),
    State("applying, a long table scrolled both ways, two columns frozen", then(applying("apps"),
          js("""() => { const tb = DBV.tables.apps, v = tb.views[0]; v.freeze = 2; paintHunt(); }"""),
          js("() => { document.querySelector('.hunt-scroll').scrollTop = 400; document.querySelector('.dbv-body').scrollLeft = 300; }")),
          [".dbv-head .dbv-th.frz-last", ".dbv-body td.frz-last"], prepare=long_table),
    State("applying, a long companies table scrolled to its end", then(applying("companies"),
          js("() => { const s = document.querySelector('.hunt-scroll'); s.scrollTop = s.scrollHeight; }")),
          [".dbv-view[data-table=companies] .dbv-body tbody tr"], prepare=long_table),
    State("applying, progress as a board", then(applying("apps"), click(".dbv-tab[data-view=v3]")), [".dbv-board .dbv-card"], prepare=companies),
    State("applying, progress grouped by status", then(applying("apps"), js("""() => { const tb = DBV.tables.apps, v = tb.views[1];
        tb.active = v.id; v.group = 'status'; v.sorts = [{key: 'role', dir: 'desc'}]; paintHunt(); }""")), [".dbv-group .dbv-fold", ".dbv-tool.on"],
          prepare=companies),
    State("applying, a status picked in its cell", then(applying("apps"), click(".dbv-view tbody tr >> nth=0 >> td[data-key=status]")),
          [".float.dbv-options"], prepare=companies),
    State("applying, a cell typed over", then(applying("apps"), click(".dbv-view tbody tr >> nth=0 >> td[data-key=referral]")),
          [".float.dbv-textpanel"], prepare=companies),
    State("applying, the resume sent picked in its cell", then(applying("apps"),
                                                               lambda pg, c: pg.click(".dbv-view tbody tr >> nth=0 >> td[data-key=sent]", position={"x": 6, "y": 6}),
                                                               wait(".float.sentpop #sentpop-versions .lb-opt")),
          [".float.sentpop #sentpop-subsets .lb-opt.on", ".float.sentpop #sentpop-versions .lb-opt"], prepare=companies),
    State("applying, the calendar", then(applying("apps"), click(".dbv-tab[data-view=v4]")), [".dbv-cal"], prepare=companies),
    State("applying, the Gantt chart", then(applying("apps"), click(".dbv-tab[data-view=v5]")), [".dbv-gantt"], prepare=companies),
    State("applying, the world map", then(applying("apps"), click(".dbv-tab[data-view=v6]")), [".dbv-map .dbv-mapstage"], prepare=companies),
    State("applying, the companies' map", then(applying("companies"), click(".dbv-tab[data-view=v2]")), [".dbv-map .dbv-mapstage"], prepare=companies),
    State("applying, a filter being set", then(applying("apps"), click(".dbv-chip[data-key=status]")), [".float.dbv-filterpanel .dbv-check"],
          prepare=companies),
    State("applying, sorts being set", then(applying("apps"), js("() => { DBV.tables.apps.views[0].sorts = [{key: 'events', dir: 'desc'}]; paintHunt(); }"),
                                            click("#dbv-apps-sort"), click(".float .select.dbv-sortkey")), [".float.dbv-sortpanel .dbv-inlist"],
          prepare=companies),
    State("applying, the properties panel", then(applying("apps"), click("#dbv-apps-props")), [".float.dbv-propspanel .dbv-proprow"], prepare=companies),
    State("applying, companies with every property, wrapped", then(applying("companies"), js("""() => {
        const v = DBV.tables.companies.views[0]; v.columns = companyProps().map((p) => ({key: p.key, width: null, hidden: false, wrap: true})); paintHunt(); }""")),
          [".dbv-td.wrap"], prepare=filled_companies),
    State("applying, platforms, one signed out", then(applying("platforms"), wait(".dbv-view tbody tr"),
                                                      js("() => { F.sites[0].signed_out = true; paintHunt(); }")),
          [".htable .state-chip.s-warn"]),
    # the user's own view, 2026-11-16: the Sign-in column narrowed to 72px and wrapped; "需要登录" ran past its cell
    State("applying, platforms, signed out in a narrow wrapped column", then(applying("platforms"), wait(".dbv-view tbody tr"),
          js("""() => { const v = DBV.tables.platforms.views[0];
              v.columns = [{key: 'name', width: 211, hidden: false, wrap: true}, {key: 'profile', width: 151, hidden: false, wrap: true},
                           {key: 'signin', width: 72, hidden: false, wrap: true}, {key: 'apps', width: 198, hidden: false, wrap: true}];
              F.sites.forEach((s) => { s.signed_out = true; }); paintHunt(); }""")),
          [".htable .dbv-td.wrap .state-chip.s-warn"]),
    State("applying, a platform's personal-information fields", then(open_platform, wait("#fill-form .ffm-row"),
          js("() => document.querySelector('#fill-form').scrollIntoView()")),
          ["#fill-form .ffm-row.ffm-open", "#fill-form .ffm-rule", "#fill-form .ffm-own", "#fill-form .ffm-fill", "#fill-form .ffm-lead"],
          prepare=site_with_fields),
    State("applying, a platform not read yet", then(open_platform, wait("#fillspace .fill-start")), ["#fillspace .fill-start"]),
    State("applying, a platform's copy in conflict", then(open_platform, wait("#fill-tabs .fv-tab.on"), linkedin_conflict,
                                                          wait(".ff.conflict .ff-conflict")),
          [".ff-conflict", "#fill-tabs .fs-n.warn", ".fill-banner.warn"], prepare=read_linkedin),
    State("applying, a platform in trouble", then(open_platform, wait("#fill-tabs .fv-tab.on")),
          [".fill-banner.warn"], prepare=linkedin_in_trouble),
    State("plan, empty", plan, ["#planspace .plan-empty", "#chat .chat-welcome"]),
    State("plan, not loaded", then(plan, js(f"() => {{ P.data = null; P.error = '{LONG_FAIL}'; paintPlan(); }}")),
          ["#planspace .plan-empty.failed .btn"]),
    State("interviews, not loaded", then(interviews, js(f"() => {{ IV.data = null; IV.error = '{LONG_FAIL}'; paintInterview(); }}")),
          ["#interviewspace .load-failed .btn"]),
    State("plan, a long document", then(plan, wait("#planspace .plan-doc")), ["#planspace .plan-doc li.task .check", "#planspace .plan-doc table"],
          prepare=plan_versions),
    State("plan, being edited while Claude changed it", then(plan, click("#plan-edit"), wait("#planspace .plan-text"),
          js("() => { P.stale = true; paintPlanEditBar(); }")), ["#planspace .plan-text", "#planspace .pe-stale", "#planspace .plan-why"],
          prepare=plan_versions),
    State("plan, its versions and a comparison", then(plan, click("#plan-versions"), click(".plan-side .ps-item >> nth=2"),
          wait(".plan-vbar"), click(".plan-vbar [role=radio] >> nth=1")), [".plan-side .ps-why", ".plan-diff .dl-add"], prepare=plan_versions),
    # ---- Interviews (docs/INTERVIEW.md)
    # a Chinese resume: its sections' names (教育背景) are Chinese, which can break between any two characters, so a
    # row squeezing the name stacked it over two lines; the English sample's "Education" could not break (2026-12-15)
    State("interviews, a Chinese resume, education folded",
          then(lambda pg, c: choose(pg, "#subset-select", "RES-TECH-ZH"), iv_open(), wait("#interviewspace details.iv-sec .iv-shint")),
          ["#interviewspace details.iv-sec:not([open]) .iv-shint"]),
    State("interviews, the general preparation, nothing open", then(iv_open(), wait("#interviewspace .iv-detail.empty")),
          ["#interviewspace .iv-detail.empty .iv-empty", "#interviewspace .iv-group[data-cat='entry'] .iv-entry", "#chat .chat-welcome"]),
    State("interviews, an application with long questions, a long one open",
          then(iv_open("iv", {"src": "iv", "path": [1]}), wait("#interviewspace .iv-detail .iv-qtext")),
          ["#interviewspace .iv-q.on", "#interviewspace .iv-progress .iv-bar", "#interviewspace .iv-next", "#interviewspace .iv-fu .iv-fu",
           "#interviewspace .iv-basis"], prepare=iv_data),
    State("interviews, an entry's question open with its resume beside it, answers hidden",
          then(iv_open("iv", {"src": "EXP-002", "path": [0]}, hidden=True), wait("#interviewspace .iv-detail .iv-reveal")),
          ["#interviewspace .iv-basis .iv-bullets li", "#interviewspace .iv-reveal", "#interviewspace .iv-hide.on"], prepare=iv_data),
    State("interviews, an application deleted after its interview was made", then(iv_open("iv_gone"), wait("#interviewspace .iv-sub.warn")),
          ["#interviewspace .iv-sub.warn"], prepare=iv_data),
    State("interviews, the list of interviews", then(iv_open("iv"), click("#iv-pick"), wait(".float .lb-opt")),
          [".float .lb-opt .lb-desc", ".float .lb-group", ".float .lb-opt .st-mark"], prepare=iv_data),
    State("interviews, a mock interview's scores open", then(iv_open("iv", tab="mock", rec="iv_mock"), wait("#interviewspace .iv-total-n")),
          ["#interviewspace .iv-rec.on .iv-score", "#interviewspace .iv-item .iv-pts", "#interviewspace .iv-item-fb", "#interviewspace .iv-mock-opts"],
          prepare=iv_data),
    State("interviews, a mock interview under way", then(iv_open("iv", tab="mock", going=True), wait("#interviewspace .iv-mock-card.going")),
          ["#interviewspace .iv-mock-end", "#interviewspace .iv-detail.empty"], prepare=iv_data),
    State("interviews, a real round's review open", then(iv_open("iv", tab="review", rec="iv_real"), wait("#interviewspace .iv-rec-round")),
          ["#interviewspace .iv-item.edit .iv-went-seg", "#interviewspace .iv-rec-notes", "#interviewspace .iv-rec.ahead", "#interviewspace .iv-rec-state.done"],
          prepare=iv_data),
    State("interviews, a question asked in a round, with how it went before",
          then(iv_open("iv", {"src": "iv", "path": [1]}), wait("#interviewspace .iv-practice")),
          ["#interviewspace .iv-practice .iv-pr", "#interviewspace .iv-q .iv-asked", "#interviewspace details.iv-sec"], prepare=iv_data),
    # ---- plugins (docs/PLUGINS.md): last, since turning them on adds workspaces to the top bar
    State("plugins, a table with long records", plugin_ws(), ["#pluginspace .dbv-view[data-table='p.civil-service.positions'] tbody tr"],
          prepare=plugin_records),
    State("plugins, a table as a board", then(plugin_ws(), js("() => { DBV.tables['p.civil-service.positions'].active = 'v2'; paintPluginspace(); }"),
          wait("#pluginspace .dbv-view[data-layout=board]")), ["#pluginspace .dbv-view[data-layout=board] .dbv-card"], prepare=plugin_records),
    State("plugins, a record's page", then(plugin_ws(), click("#pluginspace .dbv-title >> nth=0"), wait("#pluginspace .plugin-pair")),
          ["#pluginspace .plugin-pair .select", "#pluginspace .plugin-pair .pick-field"], prepare=plugin_records),
    State("plugins, a plugin's empty table", then(plugin_ws("phd-applications", "programs")), ["#pluginspace .plugin-empty"], prepare=plugin_records),
    State("plugins, linked records in a table", then(js("() => { PW.col['phd-applications'] = 'programs'; }"), plugin_ws("phd-applications", "programs")),
          ["#pluginspace .dbv-view[data-table='p.phd-applications.programs'] tbody tr", "#pluginspace .dbv-td .plugin-rel"], prepare=phd_records),
    State("plugins, a record's page with what links to it",
          then(js("() => { PW.col['phd-applications'] = 'universities'; }"), plugin_ws("phd-applications", "universities"),
               click("#pluginspace .dbv-title >> nth=0"), wait("#pluginspace .plugin-backlinks .plugin-linkrow")),
          ["#pluginspace .plugin-backlinks .plugin-linkrow", "#pluginspace .plugin-backlinks .state-chip"], prepare=phd_records),
    State("plugins, picking linked records",
          then(js("() => { PW.col['phd-applications'] = 'programs'; }"), plugin_ws("phd-applications", "programs"),
               click("#pluginspace .dbv-title >> nth=0"), click("#pluginspace .plugin-relbtn[data-key=supervisors]"), wait(".plugin-relpick .lb-opt.on")),
          [".plugin-relpick .lb-opt", ".plugin-relpick input"], prepare=phd_records),
    State("plugins, picking from a table with nothing in it",
          then(js("() => { PW.col['phd-applications'] = 'programs'; }"), plugin_ws("phd-applications", "programs"),
               click("#pluginspace .dbv-title >> nth=0"), click("#pluginspace .plugin-relbtn[data-key=university]"), wait(".plugin-relpick .lb-empty")),
          [".plugin-relpick .lb-empty"], prepare=phd_one_programme),
    State("plugins, in Settings", then(js("() => openSettings('plugins')"), wait("#plugins-settings .plugin-row")), ["#plugins-settings .plugin-row .set-switch"],
          prepare=plugin_records),
    State("plugins, the market while it can't be reached", then(js("() => openSettings('plugins')"), click("#plugin-market-open"),
          wait(".modal.market .market-row")), [".modal.market .market-row", ".modal.market .fs-status.warn"], prepare=plugin_records),
]


def run_state(pg, server, st: State):
    c = Ctx(server)
    if st.prepare:
        st.prepare(c)
    problems: list[str] = []
    for lang in dict.fromkeys(lg for _, lg in LOOKS):
        open_window(pg, server, lang)
        st.show(pg, c)
        for sel in st.covers:
            try:
                pg.wait_for_selector(sel + " >> visible=true", timeout=WAIT_MS)   # any one of them shown
            except Exception as e:  # noqa: BLE001  says what is on screen instead, so a red run explains itself
                seen = {s: pg.locator(s).count() for s in st.covers}
                raise AssertionError(f"{st.name} [{lang}]: {sel} never showed; on screen: {seen}") from e
        for (w, h), lg in LOOKS:
            if lg == lang:
                pg.set_viewport_size({"width": w, "height": h})
                fitted(pg)
                problems += look(pg, f"{st.name} [{lang} {w}]", scrolled=(w, lg) in ((1280, "zh"), (800, "zh")))
        for (w, h), lg in TIGHT:
            if lg == lang:
                pg.set_viewport_size({"width": w, "height": h})
                pg.evaluate(SQUEEZE_MIDDLE)
                fitted(pg)
                problems += look(pg, f"{st.name} [{lang} {w}, middle at 600px]")
                pg.evaluate(UNSQUEEZE)
    return problems


PLAIN = [s for s in STATES if not s.needs]
CONNECTED = [s for s in STATES if "connected" in s.needs]


DRAG_MAP = r"""
async () => {
  const out = [];
  for (const ws of ['resume', 'jobs', 'fill', 'plan', 'interview']) {
    document.querySelector(`.ws-btn[data-ws=${ws}]`).click();
    await new Promise(r => setTimeout(r, 400));
    // app-region is inherited: what a point does is what the box drawn on top there says
    const end = innerWidth - parseFloat(getComputedStyle(document.querySelector('.topbar')).paddingRight);
    const dead = new Set(), grabbed = new Set();
    for (let y = 2; y < 50; y += 6) for (let x = 2; x < end; x += 4) {
      const el = document.elementFromPoint(x, y);
      if (!el) continue;
      const control = el.closest('button, a, input, select, textarea, [role=button], [role=tab], [role=combobox], .select');
      const moves = getComputedStyle(el).appRegion === 'drag';
      const name = (control || el).id || String((control || el).className).split(' ')[0] || el.tagName;
      if (!control && !moves) dead.add(name);
      if (control && moves) grabbed.add(name);
    }
    if (dead.size) out.push(`${ws} ${innerWidth}: empty spots that don't move the window, over ${[...dead].join(', ')}`);
    if (grabbed.size) out.push(`${ws} ${innerWidth}: controls that would move the window: ${[...grabbed].join(', ')}`);
  }
  return out;
}
"""


def test_a_panel_over_the_header_does_not_move_the_window(win, server):
    """The part of the header an open list lies over is not a place to move the window by; it goes with the list."""
    open_window(win, server, "zh")
    win.evaluate("() => { document.documentElement.classList.add('own-titlebar'); document.querySelector('#subset-select').click(); }")
    win.wait_for_selector(".float.in")
    win.wait_for_function("() => getComputedStyle(document.querySelector('.float')).transform === 'none'")
    got = win.evaluate("""() => { const bar = document.querySelector('.topbar').getBoundingClientRect(), p = document.querySelector('.float').getBoundingClientRect(), s = document.querySelector('.bar-shield');
        const r = s && s.getBoundingClientRect();
        return { over: bar.bottom - p.top, shield: r && [r.left - p.left, r.width - p.width, r.top - p.top, r.bottom - bar.bottom], region: s && getComputedStyle(s).appRegion }; }""")
    if got["over"] > 0:
        assert got["region"] == "no-drag" and all(abs(x) < 1 for x in got["shield"]), got
    else:
        assert got["shield"] is None, got
    # one pushed further up covers more
    win.evaluate("() => { const f = Float.cur; f.panel.style.top = '12px'; shieldBar(f.panel); }")
    assert win.evaluate("() => Math.round(document.querySelector('.bar-shield').getBoundingClientRect().top)") >= 12
    win.keyboard.press("Escape")
    assert win.locator(".bar-shield").count() == 0


def test_every_empty_spot_of_the_header_moves_the_window(win, server):
    """The header row is the title bar: anywhere between its controls drags the window, a control never does
    (user report 2026-11-11: most of 网申's header couldn't be dragged)."""
    open_window(win, server, "zh")
    problems = []
    for w in (1100, 1440, 1920):
        win.set_viewport_size({"width": w, "height": 900})
        fitted(win)
        settle(win)
        problems += win.evaluate(DRAG_MAP)
    assert not problems, "\n" + "\n".join(problems)


MANY_PLUGINS = r"""
async () => {
  // fifteen plugins on, with long names: each a workspace with its button in the top bar
  const base = PL.list.find((p) => p.manifest);
  const names = ['各国博士申请（欧洲方向）', '海外人才计划', '选调生', '教师编制考试', '国企校招', '军队文职', '银行秋招', '研究生推免',
                 '博士后进站', '高校人才招聘', '医疗卫生系统招聘', '事业单位联考'];
  PL.list = [...PL.list.map((p) => ({ ...p, on: !!p.manifest })), ...names.map((n, i) => ({ ...base, id: 'many-' + i, on: true,
    manifest: { ...base.manifest, id: 'many-' + i, name: { zh: n, en: n } } }))];
  paintPluginButtons();
  const out = [];
  const bar = document.querySelector('.topbar');
  const last = pluginsOn()[pluginsOn().length - 1];
  for (const ws of ['resume', 'jobs', 'fill', 'plan', 'interview', 'p.' + base.id, 'p.' + last.id]) {
    setWorkspace(ws);
    await new Promise((r) => setTimeout(r, 300));
    // the empty width along the bar's middle line: points with no control under them
    let room = 0;
    const end = innerWidth - parseFloat(getComputedStyle(bar).paddingRight);
    for (let x = 0; x < end; x += 2) {
      const el = document.elementFromPoint(x, 25);
      if (el && !el.closest('button, a, input, select, textarea, [role=button], [role=tab], [role=combobox], .select, .save-status:not(:empty)')) room += 2;
    }
    const on = document.querySelector(`.ws-btn[data-ws="${ws}"]`);
    if (room < 120) out.push(`${ws} ${innerWidth}: only ${room}px of the title bar left to drag the window by`);
    if (bar.scrollWidth > bar.clientWidth + 1) out.push(`${ws} ${innerWidth}: the top bar overflows`);
    if (!on || !on.getClientRects().length) out.push(`${ws} ${innerWidth}: the workspace on screen has no button`);
    const hidden = document.querySelectorAll('.plugin-ws.hidden').length;
    if (hidden && !document.querySelector('.ws-more:not(.hidden)')) out.push(`${ws} ${innerWidth}: ${hidden} plugins hidden, no menu for them`);
  }
  return out;
}
"""


def test_many_plugins_keep_room_to_drag_the_window(win, server):
    """Each plugin is a workspace in the top bar, which is the window's title bar: however many are on, what doesn't
    fit goes into a menu, the one on screen keeps its button, and room to drag the window stays (user 2026-11-12)."""
    open_window(win, server, "zh")
    win.wait_for_function("() => PL.loaded")
    problems = []
    for w in (1100, 1440, 1920):
        win.set_viewport_size({"width": w, "height": 900})
        fitted(win)
        settle(win)
        problems += win.evaluate(MANY_PLUGINS)
        if w == 1100:   # each style and text size has letters of another width: the bar is fitted again as one is picked
            plugins = win.evaluate("() => PL.list.length")
            for look, text in (("linear", "lg"), ("pi", "md"), ("things", "lg"), ("studio", "lg"), ("notion", "md")):
                win.evaluate("([look, text]) => { PL.list = PL.list.filter((p) => !p.id.startsWith('many-')); wearLook({ look, text }); }", [look, text])
                problems += [f"{look} {text}: {p}" for p in win.evaluate(MANY_PLUGINS)]
                assert win.evaluate("() => PL.list.length") == plugins
            win.evaluate("() => { PL.list = PL.list.filter((p) => !p.id.startsWith('many-')); }")
    assert not problems, "\n" + "\n".join(problems)


def test_an_empty_country_list_in_the_profile_shows_nothing(win, server):
    """2026-11-13: a country list with nothing picked showed the word "false"; a record just added has none."""
    st = next(s for s in STATES if s.name == "resume, the profile's where you can work")
    work_status(Ctx(server))
    open_window(win, server, "en")
    st.show(win, Ctx(server))
    win.click("[data-key='work-rights'] .wr-add")
    win.wait_for_selector(".sel-search .sel-search-in")                 # a new record opens its country list
    win.keyboard.press("Escape")
    text = win.inner_text("[data-key='work-rights'] .wr-row >> nth=-1")
    assert "false" not in text and "true" not in text, text


def pick(win, typed):
    """Type into the open searchable list and take its first match."""
    win.wait_for_selector(".sel-search .sel-search-in")
    win.keyboard.type(typed)
    win.wait_for_selector(".sel-search .sel-search-list .lb-opt")
    win.keyboard.press("Enter")


def test_where_you_can_work_is_one_record_per_country_with_rough_dates(win, server):
    """2026-11-13: one record per country (China: citizen; Australia: a 485 visa from about 2027-07), each date
    marked when only roughly known; the first shape (a list per status) is read as records and saved as them.
    2026-11-14: the country and the visa are picked from lists, and "where you look for work" went: a record is it."""
    st = next(s for s in STATES if s.name == "resume, the profile's where you can work")
    studio = server.inst.studio
    prof = dict(studio.state()["doc"]["profile"])
    prof["work"] = {"citizen": ["CN"], "targets": ["AU"]}                 # the first shape
    studio.update_item("profile", None, prof, None)
    open_window(win, server, "en")
    st.show(win, Ctx(server))
    assert win.inner_text("[data-key='work-rights'] .wr-row >> nth=0 >> .wr-country").startswith("China")
    assert not win.query_selector("[data-key='work-targets']")
    win.click("[data-key='work-rights'] .wr-add")
    row = "[data-key='work-rights'] .wr-row >> nth=1"
    pick(win, "Austral")
    assert win.locator(f"{row} >> .wr-status").get_attribute("data-value") == "work"   # a second record starts as a work visa
    win.click(f"{row} >> .wr-visa")
    pick(win, "485")                                                      # by its subclass
    win.click(f"{row} >> .wr-month[data-key=from]")
    win.click(".month-pop .mp-next")
    win.click(".month-pop .mp-m >> nth=6")
    win.click(f"{row} >> .wr-rough >> nth=0")
    year = win.evaluate("() => new Date().getFullYear()") + 1
    work = lambda: studio.state()["doc"]["profile"].get("work") or {}
    wait_until(lambda: work().get("rights") == [{"country": "CN", "status": "citizen"},
                                                {"country": "AU", "status": "work", "visa": "Temporary Graduate visa (subclass 485)", "from": f"{year}-07~"}],
               msg="saved as records")
    assert "citizen" not in work() and "targets" not in work()
    assert win.get_attribute(f"{row} >> .wr-rough >> nth=0", "aria-checked") == "true"
    # a student visa is a different list: the 485 isn't one, so it goes; the dates stay
    win.click(f"{row} >> .wr-status")
    win.click(".listbox .lb-opt[data-value=study]")
    wait_until(lambda: work()["rights"][1] == {"country": "AU", "status": "study", "from": f"{year}-07~"}, msg="485 dropped for study")
    win.click(f"{row} >> .wr-visa")
    win.wait_for_selector(".sel-search .lb-opt")
    assert win.inner_text(".sel-search .sel-search-list").startswith("Student visa (subclass 500)")


def test_a_country_is_found_by_the_start_of_its_name_and_picked_from_the_whole_list(win, server):
    """2026-11-13: typing 日 offered 尼日利亚 before 日本. 2026-11-14: a country is picked from a list that is all
    there before typing (in the language's own order), typing only narrows it; a country already in another
    record isn't offered twice."""
    st = next(s for s in STATES if s.name == "resume, the profile's where you can work")
    work_status(Ctx(server))
    open_window(win, server, "zh")
    st.show(win, Ctx(server))
    win.click("[data-key='work-rights'] .wr-add")
    win.wait_for_selector(".sel-search .sel-search-list .lb-opt")
    names = win.eval_on_selector_all(".sel-search .sel-search-list .lb-opt", "els => els.map((e) => e.innerText.trim())")
    assert len(names) > 200 and names[0].startswith("阿")               # by pinyin, as Chinese lists sort
    assert "中国" not in names and "澳大利亚" not in names and "英国" not in names
    pick(win, "日")
    rights = lambda: (server.inst.studio.state()["doc"]["profile"].get("work") or {}).get("rights", [])
    wait_until(lambda: rights()[-1]["country"] == "JP", msg="日本 first")
    win.click("[data-key='work-rights'] .wr-add")
    win.wait_for_selector(".sel-search .sel-search-in")
    win.keyboard.type("new zea")                                          # by its English name too
    win.wait_for_selector(".sel-search .sel-search-list .lb-opt")
    assert "新西兰" in win.inner_text(".sel-search .sel-search-list")


def test_a_visa_not_listed_is_typed_whole_and_a_listed_one_never_kept_misspelt(win, server):
    """2026-11-14: a visa is picked from its country's list; a country with none listed (France) still takes the
    visa's name as typed, while a typed word that matches a listed visa only offers the listed one."""
    st = next(s for s in STATES if s.name == "resume, the profile's where you can work")
    work_status(Ctx(server))
    open_window(win, server, "en")
    st.show(win, Ctx(server))
    row = "[data-key='work-rights'] .wr-row[data-status=work]"
    win.click(f"{row} >> .wr-visa")
    win.wait_for_selector(".sel-search .sel-search-in")
    win.keyboard.type("graduate")
    win.wait_for_selector(".sel-search .lb-opt")
    assert not win.query_selector(".sel-search .sel-create")              # "Use “graduate”" would save a misspelt one
    win.keyboard.press("Escape")
    win.click("[data-key='work-rights'] .wr-add")
    pick(win, "France")
    last = "[data-key='work-rights'] .wr-row >> nth=-1"
    win.click(f"{last} >> .wr-visa")
    win.wait_for_selector(".sel-search .sel-search-none")
    assert "listed" in win.inner_text(".sel-search .sel-search-none")
    win.keyboard.type("Talent Passport")
    win.wait_for_selector(".sel-search .sel-create")
    win.keyboard.press("Enter")
    rights = lambda: (server.inst.studio.state()["doc"]["profile"].get("work") or {}).get("rights", [])
    wait_until(lambda: rights()[-1] == {"country": "FR", "status": "work", "visa": "Talent Passport"}, msg="typed visa kept")
    assert win.inner_text(f"{last} >> .wr-visa").strip() == "Talent Passport"


def test_a_companys_nature_is_picked_from_the_profiles_countries_in_groups(win, server):
    """2026-11-14: the nature list showed every country's kinds in one indented run with no group names, and
    the profile's countries weren't read (it still looked for the first shape's lists). Then (user, the same day):
    the kinds every country has repeated what a country names its own way (民企 and "Private company"). Now: the
    company's own country's kinds when it has a list, else those of each country in the profile; then only the
    common kinds those lists leave out (Australia names no private company, so it keeps "Private company")."""
    st = next(s for s in STATES if s.name == "applying, a company's nature list open")
    work_status(Ctx(server))
    server.inst.hunt.update_company("C1", {"nature": ""})
    open_window(win, server, "en")
    st.show(win, Ctx(server))
    groups = lambda: win.eval_on_selector_all(".dbv-options .lb-group", "els => els.map((e) => e.innerText.trim())")  # noqa: E731
    opts = lambda: win.eval_on_selector_all(".dbv-options .lb-opt", "els => els.map((e) => e.innerText.trim())")  # noqa: E731
    assert groups() == ["China", "Other kinds"], groups()                 # a company in Shanghai
    assert "Private company (民企)" in opts() and "Private company" not in opts() and "Australian Public Service (APS)" not in opts()
    win.keyboard.press("Escape")
    win.click(".dbv-view tr[data-id='C2'] td[data-key='nature']")        # a company in Sydney
    win.wait_for_selector(".dbv-options .lb-group")
    assert groups() == ["Australia", "Other kinds"], groups()
    assert "Private company" in opts() and "Private company (民企)" not in opts()


def test_a_list_opens_downward_while_it_has_room_and_never_over_the_title_bar(win, server):
    """2026-11-14: a company's nature list, opened from a cell low in the table, grew upward over the window's
    minimise / maximise / close buttons although 300px were free below. A list opens on its side while that side
    holds a usable list (it scrolls inside), and one that must go up stops under the top bar."""
    open_window(win, server, "en")
    got = win.evaluate("""() => {
        const bar = document.querySelector(".topbar").getBoundingClientRect().bottom;
        const at = (y) => {
            const a = h("button", { style: `position:fixed;left:200px;top:${y}px;height:30px;width:200px` }, "x");
            document.body.append(a);
            const p = h("div", { class: "listbox" }, ...Array.from({ length: 40 }, (_, i) => h("div", { class: "lb-opt" }, "Option " + i)));
            openFloat(a, p);
            const r = p.getBoundingClientRect(), ar = a.getBoundingClientRect();
            const out = { side: p.dataset.side, top: r.top, bottom: r.bottom, below: ar.bottom, above: ar.top };
            closeFloat(); a.remove();
            return out;
        };
        return { bar, H: innerHeight, room: at(innerHeight - 330), tight: at(innerHeight - 80) };
    }""")
    room, tight = got["room"], got["tight"]
    assert room["side"] == "bottom" and room["top"] >= room["below"] and room["bottom"] <= got["H"], got
    assert tight["side"] == "top" and tight["top"] >= got["bar"] and tight["bottom"] <= tight["above"], got


def test_typing_in_a_field_lays_out_only_its_own_part_of_the_window(win, server):
    """2026-11-14: "输入框输入字符的时候很卡". The panes sat in grid rows sized by their content (the default "auto"
    row), so each keystroke laid out the whole pane again: 55 ms a key against 5 with the user's own 15,000px
    document. No pane that scrolls may sit in a grid row sized by its content, in any workspace."""
    open_window(win, server, "en")
    bad = []
    for ws in ("resume", "jobs", "fill", "plan", "interview"):
        win.evaluate(f"() => setWorkspace('{ws}')")
        win.wait_for_selector(f"body[data-ws={ws}]")
        settle(win)
        bad += win.evaluate("""(ws) => {
            const out = new Set();
            for (const el of document.querySelectorAll('body *')) {
                const cs = getComputedStyle(el);
                if (!/(auto|scroll)/.test(cs.overflowY) || el.clientHeight < 100) continue;
                for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
                    const ps = getComputedStyle(p);
                    if (ps.display.includes('grid') && ps.gridAutoRows === 'auto' && ps.gridTemplateRows.split(' ').length === 1)
                        out.add(ws + ': ' + (p.id ? '#' + p.id : p.className) + ' holds ' + (el.id ? '#' + el.id : el.className) + ' in a row sized by its content');
                }
            }
            return [...out];
        }""", ws)
    assert not bad, "\n".join(bad)


def test_a_long_tracks_button_is_cut_at_its_end_not_its_start(win, server):
    """2026-11-13: the tracks named in the head of Today were a bare text node in a centred button, so a long name
    stuck out of both sides and the start of the first track's name was cut off."""
    st = next(s for s in STATES if s.name == "applying, companies, one with its nature")
    tracks_by_nature(Ctx(server))
    open_window(win, server, "en")
    st.show(win, Ctx(server))
    win.wait_for_selector("#hunt-tracks", state="visible")
    for w in (800, 1280):
        win.set_viewport_size({"width": w, "height": 800})
        fitted(win)
        win.wait_for_timeout(150)
        # the names are in an element of their own, inside the button, cut at its end with an ellipsis
        got = win.evaluate("""() => {
            const btn = document.querySelector('#hunt-tracks'), el = btn.querySelector(':scope > span');
            if (!el) return {text: 'a bare text node'};
            const b = btn.getBoundingClientRect(), r = el.getBoundingClientRect();
            return {left: Math.round(r.left - b.left), right: Math.round(b.right - r.right), cut: el.scrollWidth > el.clientWidth,
                    ellipsis: getComputedStyle(el).textOverflow === 'ellipsis'};
        }""")
        assert got.get("left", -1) >= 0 and got["right"] >= 0 and got["ellipsis"], (w, got)


def test_right_hand_tools_sit_next_to_the_settings_button(win, server):
    """Applying's browser chip stood halfway along the header, neither left nor right (user report 2026-11-11):
    the workspace's tools and the row each had a spacer, and they split the free room."""
    open_window(win, server, "zh")
    gaps = {}
    for w in (1100, 1920):
        win.set_viewport_size({"width": w, "height": 900})
        fitted(win)
        for ws in ("jobs", "fill"):
            win.click(f".ws-btn[data-ws={ws}]")
            settle(win)
            gaps[f"{ws} {w}"] = win.evaluate("""() => {
                const tools = [...document.querySelectorAll('#ws-tools > *')].filter(e => e.getBoundingClientRect().width);
                const last = tools[tools.length - 1].getBoundingClientRect();
                return Math.round(document.querySelector('#settings-btn').getBoundingClientRect().left - last.right);
            }""")
    assert all(g <= 24 for g in gaps.values()), gaps


def test_a_number_in_a_round_badge_sits_in_its_middle(win, server):
    """BOSS直聘's ① had its 1 near the bottom of the circle (user report 2026-11-15): the badge centred the font's
    whole line box, and Noto Sans SC has far more room above its digits than below. Measured on the ink: the
    digits' top and bottom gaps differ by at most a pixel, in every round badge that holds a number."""
    open_window(win, server, "zh")
    win.click(".ws-btn[data-ws=fill]")
    settle(win)
    gaps = win.evaluate("""async () => {
      const host = document.createElement('div');
      // align-items:flex-start: each badge starts on a whole pixel. Centred against the taller buttons the pin dot sat
      // at a quarter pixel, and the text's baseline snapping to the pixel grid read as 1.5 px off on CI's Edge
      host.style.cssText = 'position:fixed;left:20px;top:20px;z-index:99999;display:flex;align-items:flex-start;gap:12px;background:var(--panel);padding:8px';
      host.innerHTML = '<div class="fill-sites"><button class="fs-site">BOSS直聘<span class="fs-n">1</span></button>'
        + '<button class="fs-site">X<span class="fs-n warn">!</span></button><button class="fs-site">Y<span class="fs-n">12</span></button></div>'
        + '<span class="dbv-pindot">3</span><span class="req-match">2</span>';
      document.body.append(host);
      // the canvas measures with the font it has now: until the page's font is loaded in each badge's weight it falls
      // back to another (CI, 2026-12-01: 1.5 px off), so load them first
      await Promise.all([...host.querySelectorAll('.fs-n, .dbv-pindot, .req-match')].map((el) => {
        const cs = getComputedStyle(el); return document.fonts.load(`${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`, el.textContent);
      }));
      await document.fonts.ready;
      const out = {};
      for (const el of host.querySelectorAll('.fs-n, .dbv-pindot, .req-match')) {
        const cs = getComputedStyle(el), box = el.getBoundingClientRect();
        // the baseline: the text's own box (the font's ascent + descent, wherever the line put it) and the ascent
        const ctx = document.createElement('canvas').getContext('2d');
        ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
        const m = ctx.measureText(el.textContent);
        const r = document.createRange(); r.selectNodeContents(el);
        const tb = r.getClientRects()[0];
        const base = tb.top + (tb.height - (m.fontBoundingBoxAscent + m.fontBoundingBoxDescent)) / 2 + m.fontBoundingBoxAscent;
        const top = base - m.actualBoundingBoxAscent - box.top, bottom = box.bottom - (base + m.actualBoundingBoxDescent);
        out[el.className + ' ' + el.textContent] = { top: +top.toFixed(2), bottom: +bottom.toFixed(2) };
      }
      host.id = 'badge-probe';
      return out;
    }""")
    SHOTS.mkdir(parents=True, exist_ok=True)
    win.locator("#badge-probe").screenshot(path=str(SHOTS / "round-badges.png"))
    win.evaluate("document.querySelector('#badge-probe').remove()")
    # 1.5 px, not 1: font hinting draws the same digit a pixel shorter on one machine than another (the pin dot's 3:
    # 5.25 / 4.75 here, 6.25 / 4.75 on CI's Windows Server). The reported bug sat several pixels low.
    bad = {k: v for k, v in gaps.items() if abs(v["top"] - v["bottom"]) > 1.5}
    assert not bad, gaps


@pytest.mark.parametrize("st", PLAIN, ids=[s.name for s in PLAIN])
def test_layout(st, win, server):
    problems = run_state(win, server, st)
    assert not problems, "\n" + "\n".join(problems)


@pytest.mark.parametrize("st", CONNECTED, ids=[s.name for s in CONNECTED])
def test_layout_with_career_ops(st, connected, win, server):   # noqa: F811  (connected before the server starts)
    problems = run_state(win, server, st)
    assert not problems, "\n" + "\n".join(problems)


# ---------------------------------------------------------------- the catalogue covers the code
# Class names that mark a piece of UI shown only in some situations. When the web code gains one, a
# state above must show it (its selector in some `covers`), or it goes in NOT_SHOWN with the reason.
NOTICE = re.compile(r"(?:^|[\s.-])(banner|warn|warnings|update|conflict|empty|issue|error|strip|notice|toast|alert)(?:$|[\s-])")
GENERIC = {"muted"}                     # styling words that say nothing about which piece it is
NOT_SHOWN = {
    "plan-empty loading": "the plan's 'Loading…' before it arrives: one muted line, drawn like the empty plan, which is covered",
    "muted vdiff-empty": "the comparison's 'Comparing…' / 'No differences' line: one muted sentence in a wide page",
    "fill-banner ok": "the 'done' line after Claude pushed changes: needs a full browser run (test_autofill_copy_edits_conflicts_and_push)",
    "fi-op op-update": "the 'Edited' tag on a copy item: a short chip, shown in the conflict state's neighbours",
    "fi-op op-conflict": "the 'Conflict' tag: shown with the conflict state when the item is a list item; ours is a basics field",
    "ff-warn": "the over-the-limit line under a copy field: plain text under a full-width field",
    "issue": "the plain issue chip: drawn like 'issue warn', which is covered",
    "st error": "a failed tool step's icon: a fixed-size icon",
    "banner warn": "covered as '#active .banner.warn'; the other 'banner warn's are job-search pages' error lines",
    "outline-strip": "covered by 'resume, outline folded'",
}


def add_mock(server):
    """EXP-002 with interview questions: long questions, an answer, a follow-up with none yet."""
    s = state(server)
    e = next(x for x in s["doc"]["entries"] if x["id"] == "EXP-002")
    e["interview"] = [{"q": "Why did you split the pipeline into stages instead of writing one long prompt that does everything at once?",
                       "a": "One prompt drifted: questions stopped matching the slides after a few pages. " * 3,
                       "follow_ups": [{"q": "How did you notice the drift, and how did you measure it?", "a": ""}]},
                      {"q": "为什么拆成多阶段？", "a": "【待补充：一个具体例子】"}]
    server.req("PUT", "/api/item", {"kind": "entry", "id": "EXP-002", "data": e, "base": s["hashes"]["entry"]["EXP-002"]})


def classes_in_code() -> set[str]:
    found = set()
    for f in WEB.glob("*.js"):
        for m in re.finditer(r'class: "([^"]+)"', f.read_text(encoding="utf-8")):
            if NOTICE.search(m.group(1)):
                found.add(m.group(1).strip())
    return found


def test_every_notice_is_in_the_catalogue():
    covered = " ".join(sel for s in STATES for sel in s.covers)
    missing = []
    for cls in sorted(classes_in_code()):
        if cls in NOT_SHOWN:
            continue
        if not all("." + part in covered for part in cls.split() if part not in GENERIC):
            missing.append(cls)
    assert not missing, ("These conditional pieces of UI are shown by no state in STATES; add one that brings each on "
                         "screen (or a line in NOT_SHOWN saying why it needs none): " + ", ".join(missing))
