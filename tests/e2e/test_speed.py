"""Speed with a lot of data: 5,000 companies (made up here, nothing of the user's) in Applying.

2026-11-13: every switch of tab or workspace took a few tenths of a second with a few hundred companies; the goal set
is that 5,000 stay smooth. Each table then drew every row on every switch (5,000 rows: about 6 s), the server
read the companies' file eight times a look and looked at a file per company (5.6 s), and every change anywhere
fetched the whole overview again (21 MB) and drew it anew. These tests hold what fixed that: rows drawn near the
screen only, a table kept for going back to, one read of each file a look, and an unchanged overview answered with
304. The time limits are several times what a quiet machine takes, so a busy one doesn't fail them.
"""
from __future__ import annotations

import json
import os
import time

import pytest

from conftest import ROOT, e2e_browser

pytestmark = pytest.mark.e2e
N = 5000


@pytest.fixture(scope="module")
def speed_ctx():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p, e2e_browser(p, os.environ.get("STUDIO_TEST_GROUP") or "speed") as ctx:
        yield ctx


def many(server, n: int = N) -> None:
    """n companies, some with a role, written straight to the files (adding them one by one would take minutes)."""
    hunt = server.inst.hunt
    cs = [{"id": f"C{i}", "name": f"Company {i:05d}", "aliases": [f"公司{i}"], "industry": ["Software", "金融", "Mining"][i % 3],
           "strength": f"About {i} staff", "site": f"https://careers{i}.example.com",
           "places": [{"kind": "onsite", "area": ["Sydney", "上海", "Berlin"][i % 3]}],
           "created": "2026-11-01T10:00:00", "updated": "2026-11-01T10:00:00"} for i in range(1, n + 1)]
    apps = [{"id": f"A{i}", "company": f"C{i}", "role": f"Engineer {i}", "status": "saved", "channel": "site",
             "created": "2026-11-01T10:00:00", "updated": "2026-11-01T10:00:00"} for i in range(1, n + 1, 10)]
    hunt._write("companies.json", {"next": n + 1, "companies": cs})
    hunt._write("applications.json", {"next": n + 1, "applications": apps, "migrated": list(__import__("jobhunt.store", fromlist=["x"]).MIGRATIONS)})


@pytest.fixture
def big(speed_ctx, server):
    many(server)
    pg = speed_ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(server.url)
    pg.evaluate("localStorage.clear()")
    pg.reload()
    pg.wait_for_function("() => typeof S !== 'undefined' && S")
    pg.evaluate("""async () => { setWorkspace('fill'); while (!H.data || H.loading) await new Promise(r => setTimeout(r, 20));
                   await setHuntTab('companies'); }""")
    pg.wait_for_selector(".dbv-view[data-table=companies] tbody tr[data-id]")
    # what the window loads besides (the platforms, the views, the report) has come and been drawn
    # 60 s, as the layout states wait (tests/e2e/test_layout.py WAIT_MS): this is the loading, not what is timed, and
    # 5,000 companies on a machine running every group at once took more than the default 30 s (2026-12-02)
    # F.loading too: the sites are set before their first load ends, and that end draws the tables once more (it
    # landed in the middle of a test's switching, 2026-12-02)
    pg.wait_for_function("() => F.sites && !F.loading && DBV.tables && !H.loading && REPORT.at > 0", timeout=60000)
    # and the overview holds still: the companies written before the window opened can still come as a change, and
    # a change draws the table anew, so a test that keeps the table and expects it back found another (CI,
    # 2026-12-01; a fixed half second was waited here before)
    for _ in range(20):
        pg.evaluate("async () => { await (H.loading || null); window.__data = H.data; await loadHunt({ quiet: true }); }")
        if pg.evaluate("() => H.data === window.__data"):
            break
        pg.wait_for_timeout(300)
    else:
        raise AssertionError("the overview never held still")
    yield pg
    pg.close()
    assert not errors, errors


SWITCH = """async (go) => {
  const frame = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  await frame();
  const t = performance.now();
  await eval(go);
  await frame();
  return performance.now() - t;
}"""


def test_a_long_table_draws_only_the_rows_near_the_screen(big):
    rows = big.evaluate("() => document.querySelectorAll('.dbv-view tbody tr[data-id]').length")
    assert 0 < rows < 200, f"{rows} rows drawn of {N}"
    # scrolled to its foot, the last company is there
    big.evaluate("() => { const sc = document.querySelector('.hunt-scroll'); sc.scrollTop = sc.scrollHeight; }")
    big.wait_for_selector(f".dbv-view tbody tr[data-id=C{N}]", timeout=5000)
    assert big.evaluate("() => document.querySelectorAll('.dbv-view tbody tr[data-id]').length") < 300   # the top let go again
    # a search finds one far down at once
    big.fill("#table-search", f"Company {N - 3:05d}")
    big.wait_for_selector(f".dbv-view tbody tr[data-id=C{N - 3}]")
    assert big.evaluate("() => document.querySelectorAll('.dbv-view tbody tr[data-id]').length") == 1


def test_going_back_to_a_table_puts_it_back_as_it_was(big):
    big.evaluate("() => { document.querySelector('.hunt-scroll').scrollTop = 40000; }")
    # the table has noted where it was read to (its scroll listener), not a fixed pause
    big.wait_for_function("() => HUNT_SCROLL['table:companies'] === document.querySelector('.hunt-scroll').scrollTop")
    first = big.evaluate("() => document.querySelector('.dbv-view[data-table=companies]')")
    big.evaluate("() => { window.__table = document.querySelector('.dbv-view[data-table=companies]'); window.__top = document.querySelector('.hunt-scroll').scrollTop; }")
    assert first is not None
    # each switch timed three times, its fastest kept, as timeit does: a slow one is the machine busy with other
    # work (six groups on CI's four cores); a switch that draws the table anew is slow every time
    goes = ("setHuntTab('apps')", "setHuntTab('companies')", "setWorkspace('resume')", "setWorkspace('fill')")
    times = [float("inf")] * len(goes)
    # who draws the hunt anew, for the message below
    big.evaluate("""() => { const orig = paintHunt; window.__paints = [];
        window.paintHunt = function () { window.__paints.push(new Error().stack.split('\\n').slice(2, 10).map((l) => l.trim().replace(/\\(?http:\\/\\/[^/]+\\//, '').replace(/\\)$/, '')).join(' < ')); return orig.apply(this, arguments); }; }""")
    big.evaluate("() => { window.__names = ['data', 'search', 'views', 'language', 'epoch', 'pane width', 'sites', 'interviews'];"
                 " window.__box = document.querySelector('.hunt-scroll'); }")
    stamp = "() => { const s = huntStamp(); window.__stamp = s; }"
    changed = "() => window.__names.filter((_, i) => huntStamp()[i] !== window.__stamp[i])"
    # the applicant details, read after the table was drawn: no table shows them, so none is out of date by them
    # (5,000 rows were drawn anew on the first way back, 2026-12-30)
    big.evaluate("async () => { FX.data = null; await loadFacts(); }")
    rounds = changes = 0
    while rounds < 3:
        big.evaluate(stamp)
        big.evaluate("() => { window.__data = H.data; window.__paints = []; }")
        for i, go in enumerate(goes):
            times[i] = min(times[i], big.evaluate(SWITCH, go))
        if big.evaluate("() => H.data !== window.__data") and changes < 3:
            # a change came in meanwhile (the window drew it, rightly): this round says nothing about going back
            changes += 1
            big.evaluate("() => { window.__table = document.querySelector('.dbv-view[data-table=companies]'); }")
            continue
        rounds += 1
        # nothing changed: the very same table, not one drawn anew, where it was read to
        same = big.evaluate("() => document.querySelector('.dbv-view[data-table=companies]') === window.__table")
        if not same:   # said in full (pytest shortens the long lines of an assertion's message)
            raise AssertionError(json.dumps({
                "what changed": big.evaluate(changed), "drawn by, in order": big.evaluate("() => window.__paints"),
                "kept": big.evaluate("() => [...HUNT_KEPT.keys()]"),
                "old table's stamp vs now": big.evaluate("""() => { const s = window.__box._stamp || [];
                    return window.__names.filter((_, i) => s[i] !== huntStamp()[i]); }""")},
                ensure_ascii=False, indent=1))
        assert abs(big.evaluate("() => document.querySelector('.hunt-scroll').scrollTop") - big.evaluate("() => window.__top")) < 2
    assert max(times) < 400, [round(x) for x in times]


def test_an_unchanged_overview_is_not_sent_or_drawn_again(big, server):
    # the companies written before the window opened may still be on their way as a change: asked until it holds still
    same = False
    for _ in range(6):
        big.evaluate("async () => { await (H.loading || null); window.__data = H.data; window.__table = document.querySelector('.dbv-view[data-table=companies]'); }")
        big.evaluate("() => loadHunt({ quiet: true })")
        same = big.evaluate("() => H.data === window.__data && document.querySelector('.dbv-view[data-table=companies]') === window.__table")
        if same:
            break
        big.wait_for_timeout(300)
    assert same, "the same overview was drawn anew every time"
    # a change is fetched and drawn
    server.inst.hunt.update_company("C1", {"industry": "Changed industry"})
    big.evaluate("() => loadHunt({ quiet: true })")
    assert big.evaluate("() => H.data !== window.__data")
    big.wait_for_selector(".dbv-view tbody tr[data-id=C1] >> text=Changed industry")


def test_matching_roles_are_worked_out_once_per_change(server, monkeypatch):
    """The roles in the tracks came from every posting a scan kept, matched anew on every look (11 s after a start
    with 29 MB of postings, half a second after that). Now kept, in memory and on disk, until what they come from
    changes."""
    from jobhunt.postings import Postings
    calls = []
    real = Postings.matched
    monkeypatch.setattr(Postings, "matched", lambda self, *a, **k: calls.append(1) or real(self, *a, **k))
    many(server, 50)
    posts = server.inst.hunt.scanner.postings
    posts.merge("C1", [{"title": "Backend Engineer", "url": "https://careers1.example.com/1"},
                       {"title": "Accountant", "url": "https://careers1.example.com/2"}], how="route")
    posts.settings(tracks=[{"name": "Eng", "keywords": "Engineer"}])
    first = server.req("GET", "/api/hunt/matches")[1]
    again = server.req("GET", "/api/hunt/matches")[1]
    assert len(calls) == 1 and first["total"] == 1 and first["postings"] == again["postings"]
    # kept on disk: a new start (nothing in memory) reads it from there
    assert (server.inst.studio.store.cache_dir / "matches.json").is_file()
    # a change in what they come from (a new role, other tracks): worked out again, and shown
    posts.merge("C1", [{"title": "Backend Engineer", "url": "https://careers1.example.com/1"},   # a scan finds them all again
                       {"title": "Accountant", "url": "https://careers1.example.com/2"},
                       {"title": "Data Engineer", "url": "https://careers1.example.com/3"}], how="route")
    assert server.req("GET", "/api/hunt/matches")[1]["total"] == 2 and len(calls) == 2
    posts.settings(tracks=[{"name": "Eng", "keywords": "Accountant"}])
    assert [p["title"] for p in server.req("GET", "/api/hunt/matches")[1]["postings"]] == ["Accountant"]


def test_the_overview_of_many_companies_is_quick(server):
    many(server)
    server.req("GET", "/api/hunt")   # the first look: the postings read
    # the fastest of three, as timeit measures: a slow one is the request waiting on other work (on CI six groups
    # share four cores, and one look took 4.4 s that takes 0.14 s here, 2026-12-02); a slower overview is slower
    # every time, so the fastest still shows it
    took = float("inf")
    for _ in range(3):
        t = time.perf_counter()
        status, data = server.req("GET", "/api/hunt")
        took = min(took, time.perf_counter() - t)
        assert status == 200 and len(data["companies"]) == N
    assert took < 4, f"{took:.1f} s for {N} companies"   # 5.6 s before 2026-11-13, about 0.6 s after


def test_a_new_start_shows_the_table_from_what_was_worked_out_before(server, monkeypatch):
    """2026-11-13: every start worked the table out again from the postings (29 MB, 86,000 titles matched against
    the tracks: 9 s), read the list of 34,000 cities to name a few hundred (0.5 s) and built its search indexes to
    find the places written as text (1 s): the window showed "Loading…" for seconds although nothing had changed.
    Now each is kept in the cache folder with what it came from, and a new start with nothing changed reads them."""
    from jobhunt import geo
    from jobhunt.postings import Postings
    from resume.app import create_app
    many(server, 50)
    hunt = server.inst.hunt
    cs = hunt._read_rows("companies.json", "companies")
    sh = geo.find("上海")["id"]
    cs["companies"][0]["hq"] = {"kind": "onsite", "area": "Shanghai", "id": sh}
    hunt._write("companies.json", cs)
    posts = hunt.scanner.postings
    posts.merge("C1", [{"title": "Backend Engineer", "url": "https://careers1.example.com/1"},
                       {"title": "Accountant", "url": "https://careers1.example.com/2"}], how="route")
    posts.settings(tracks=[{"name": "Eng", "keywords": "Engineer"}])
    first = server.req("GET", "/api/hunt")[1]
    geo._write_kept()
    cache = server.inst.studio.store.cache_dir
    assert all((cache / n).is_file() for n in ("summary.json", "changes.json", "located.json", "cities.json"))
    # a new start: another app on the same files, nothing in memory; the postings, the matching and the list of
    # cities may not be needed
    monkeypatch.setattr(geo, "_db", None)
    monkeypatch.setattr(geo, "_memo", {"path": None, "rows": None, "key": ""})
    no = lambda what: (lambda *a, **k: (_ for _ in ()).throw(AssertionError(what + " again")))   # noqa: E731
    monkeypatch.setattr(Postings, "_view", no("the postings read"))
    monkeypatch.setattr(Postings, "_work_out_summary", no("the table worked out"))
    monkeypatch.setattr(geo, "_load", no("the list of cities read"))
    inst = create_app(server.inst.studio.store.path, watch_interval=5, prefs_dir=server.inst.studio.store.path.parent / "local2")
    try:
        overview = next(f for m, r, f in inst.app.routes if m == "GET" and r.pattern == "^/api/hunt$")
        # CPU time, not the clock's: the work is reading the kept files, and other processes on a busy machine
        # (six groups on CI's four cores) add to the clock, never to this; reading the postings again would
        t = time.process_time()
        again = overview(None)
        took = time.process_time() - t
    finally:
        inst.shutdown()
    pick = lambda d: {c["id"]: (c["postings"]["open"], c["postings"]["matching"], c.get("country")) for c in d["companies"]}   # noqa: E731
    assert pick(again) == pick(first) and pick(again)["C1"] == (2, 1, "CN")
    assert again["geo"] == first["geo"] and again["places"] == first["places"] and again["changes"] == first["changes"]
    assert took < 2, f"{took:.1f} s"   # 11 s on the user's data before; 0.15 s after


def test_the_window_opens_on_applying_with_its_table_drawn(speed_ctx, server):
    """2026-11-13: opened on Applying, the window showed and its table followed seconds later: the table was asked for
    only after the resume, the plugins and the countries, and the resume's document was laid out first though hidden.
    Now the page asks for it in its <head>, the window shows once the table is drawn, and the hidden document after."""
    many(server, 50)
    pg = speed_ctx.new_page()
    pg.goto(server.url)
    pg.evaluate("localStorage.clear(); localStorage.setItem('rs:ws', 'fill')")
    pg.add_init_script("""window.__drawn = null;
        const of = window.fetch;
        window.fetch = function (u, o) {
          if (String(u).includes('/api/drawn')) window.__drawn = { rows: document.querySelectorAll('.dbv-view tbody tr[data-id]').length,
                                                                  doc: !!document.querySelector('#editor .doc-wrap') };
          return of.apply(this, arguments);
        };""")
    pg.reload()
    pg.wait_for_function("() => typeof ui !== 'undefined' && ui.started", timeout=60000)
    at = pg.evaluate("() => window.__drawn")
    assert at and at["rows"] > 0, at            # the window shows with its table, not with "Loading…"
    assert not at["doc"]                         # the hidden document waited
    times = pg.evaluate("""() => { const r = performance.getEntriesByType('resource');
        const end = (s) => (r.find((e) => e.name.endsWith(s)) || {}).responseEnd, start = (s) => (r.find((e) => e.name.endsWith(s)) || {}).startTime;
        return { hunt: start('/api/hunt'), app: end('/app.js'), state: start('/api/state') }; }""")
    # asked for before the scripts were in. From a local server both land within a millisecond, either way round
    # (2026-11-30: 27.3 against 27.1 ms); the slowness this guards against asked hundreds of ms after the scripts ran
    assert times["hunt"] < times["app"] + 20 and times["state"] < times["app"] + 20, times
    pg.wait_for_selector("#editor .doc-wrap", state="attached")                     # and the document is there after
    pg.close()


# What scrolls, and how to bring it up. `big` holds 5,000 companies and 500 applications, so the lists are long ones.
SCROLLERS = {
    "a list with a search box": ("setWorkspace('interview'); while (!IV.data) await new Promise((r) => setTimeout(r, 50)); renderWsTools(); document.querySelector('#iv-pick').click()",
                                 ".float .sel-search-list"),
    "the companies": ("await setHuntTab('companies')", ".hunt-scroll"),
    "the applications": ("await setHuntTab('apps')", ".hunt-scroll"),
    "the resume": ("setWorkspace('resume')", "#editor"),
    "a menu": ("setWorkspace('resume'); openMenu(document.querySelector('#subset-select'), Array.from({ length: 120 }, (_, i) => ({ label: 'Item ' + i, icon: 'file', onClick: () => {} })))", ".float.menu"),
    "settings": ("openSettings('looks')", ".settings-body"),
    "the chat": ("""ui.chat.messages = Array.from({ length: 80 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', at: 1, text: 'Question ' + i,
                    blocks: [{ type: 'text', text: '## Answer ' + i + '\\n\\n' + 'A paragraph of it. '.repeat(40) }] })); renderChat()""", "#chat-log"),
}
STEPS = 60


@pytest.mark.parametrize("name", SCROLLERS)
def test_everything_scrolls_smoothly(big, name):
    """2026-12-30: a list scrolled by touchpad moved in lumps, and nothing here looked at scrolling at all. A touchpad
    sends a wheel event every 8 ms, so each step may ask little of the page (2-5 ms on a quiet machine; the limit is a frame at 60 Hz): counted as the page's own working time
    (style, layout, scripts), which a busy machine stretches less than it does the clock. What the window itself adds
    is held by the check for `app-region` in test_layout.py."""
    go, sel = SCROLLERS[name]
    big.evaluate("(go) => (0, eval)(`(async () => { ${go} })()`)", go)
    big.wait_for_selector(sel)
    big.wait_for_timeout(600)   # what came up has been drawn, and its fonts and marks with it
    at = big.evaluate("""(sel) => { const p = window.__p = document.querySelector(sel), b = p.getBoundingClientRect(); p.scrollTop = 0;
        if (p.scrollHeight - p.clientHeight < 200) for (const c of [...p.children].slice(0, 1)) c.style.paddingBottom = '1200px';   // a short one made long
        return [b.x + b.width / 2, b.y + Math.min(b.height, innerHeight - b.y) / 2, p.scrollHeight - p.clientHeight]; }""", sel)
    assert at[2] >= 200, f"{name}: nothing to scroll ({at[2]} px)"
    cdp = big.context.new_cdp_session(big)
    cdp.send("Performance.enable")
    spent = lambda: {m["name"]: m["value"] for m in cdp.send("Performance.getMetrics")["metrics"]}   # noqa: E731
    best = None
    for _ in range(2):   # the quicker of two: a pause of the machine's falls in one
        big.evaluate("() => { window.__p.scrollTop = 0; }")
        big.wait_for_timeout(100)
        a = spent()
        for i in range(STEPS):
            cdp.send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": at[0], "y": at[1], "deltaX": 0, "deltaY": 24 if i < STEPS // 2 else -24})
        b = spent()
        got = {k: 1000 * (b[k] - a[k]) / STEPS for k in ("TaskDuration", "ScriptDuration", "LayoutDuration", "RecalcStyleDuration")}
        if best is None or got["TaskDuration"] < best["TaskDuration"]:
            best = got
    print(name, {k: round(v, 2) for k, v in best.items()})
    assert best["TaskDuration"] < 16, f"{name}: a step of scrolling takes the page {best} ms"
