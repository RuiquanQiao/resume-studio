"""北森 portals read by the scan itself, and routes checked before they are kept (鹏芯微, 2026-11-05).

鹏芯微's careers site lists 24 roles. The AI's route read the drawn page, which shows 20 of them and sometimes none;
`scan-route` kept it anyway and only said "20 of 24" after, and the next scan's "read none" was shown as "the site
has probably changed". Each test here failed on the code before the fix."""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from core.i18n import t
from jobhunt import beisen, patience
from jobhunt.postings import Postings
from jobhunt.scan import Scanner
from test_hunt_agent import FakeBrowser, NoTool, hunt  # noqa: F401


class BeisenSite:
    """A 北森 portal over HTTP, as career.pxwsemi.com is: a page that names the portal, and a list API that pages
    through `rows` (`Count` is the whole list). `drops`: how many requests to cut off before answering."""

    def __init__(self, rows: list[dict], portal: str = "857dacc4-aa18-4775-b74a-eebb8f74926b"):
        self.rows, self.portal, self.asked, self.drops = rows, portal, [], 0
        site = self

        class H(BaseHTTPRequestHandler):
            def _send(self, code, body, kind):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _dropped(self):
                if site.drops:
                    site.drops -= 1
                    self.send_response(200)
                    self.send_header("Content-Length", "100000")   # promised, never sent: IncompleteRead
                    self.end_headers()
                    self.wfile.write(b"{")
                    return True
                return False

            def do_GET(self):
                if self._dropped():
                    return
                page = ('<html><head><script>var BSGlobal = {"PortalId":"' + site.portal + '"};</script></head>'
                        '<body><div id="app"></div>Powered by Beisen</body></html>')
                self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self._dropped():
                    return
                site.asked.append(body)
                if self.path != beisen.API or body.get("PortalId") != site.portal:
                    return self._send(500, b"{}", "application/json")
                n, size = body["PageIndex"], body["PageSize"]
                page = {"Code": 200, "Message": "operation success", "Count": len(site.rows),
                        "Data": site.rows[n * size:(n + 1) * size]}
                self._send(200, json.dumps(page, ensure_ascii=False).encode("utf-8"), "application/json")

            def log_message(self, *a):
                pass
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def close(self):
        self.srv.shutdown()


def role(i: int, kind: str = "2") -> dict:
    return {"Id": f"6e5432f5-1cd4-46e8-9ee9-{i:012d}", "JobAdId": 351580000 + i, "JobAdName": f"27届-工程师{i}(J{10600 + i})",
            "CategoryId": kind, "LocNames": ["广东省·深圳市"], "PostDate": "2026-10-27T09:00:00", "EndTime": "2222-02-02T00:00:00",
            "ClassificationOne": None, "Category": "校园招聘"}


def test_a_beisen_portal_is_read_whole_by_the_scan_itself(hunt, monkeypatch):
    """No route, no browser, no AI: every page of the list to the end, checked against the site's own count."""
    site = BeisenSite([role(i) for i in range(24)] + [role(99, "1")])
    monkeypatch.setattr(beisen, "PAGE", 10)   # three pages
    monkeypatch.setattr(beisen, "WAITS", (0, 0, 0))
    monkeypatch.setenv("STUDIO_BEISEN_DETECT", "on")
    try:
        ps = Postings(hunt)
        hunt.add_company({"name": "鹏芯微", "sites": [{"url": site.url + "/", "kind": "campus", "system": "北森"}]})
        browser = FakeBrowser({})
        sc = Scanner(hunt, ps, NoTool(), browser, lambda: None)
        assert [s["how"] for s in sc.plan(hunt.company("C1"))] == ["beisen"]   # its own domain: found by its page
        res = sc.scan("鹏芯微")
        assert (res["found"], res["new"], res["needs"], res["short"]) == (25, 25, "", None) and not res["errors"]
        assert browser.opened == []
        assert sorted(b["PageIndex"] for b in site.asked if b["PageSize"] == 10) == [0, 1, 2]   # read a few at a time
        p = next(x for x in ps.all() if x["title"] == "27届-工程师3(J10603)")
        assert (p["url"], p["location"], p["batch"], p["posted"], p["deadline"]) == \
            (site.url + "/campus/detail?jobAdId=6e5432f5-1cd4-46e8-9ee9-000000000003", "深圳", "campus", "2026-10-27", "")
        assert p["category"] == ""   # 北森's "校园招聘" is the batch, never shown a second time as its category
        assert next(x for x in ps.all() if x["title"].startswith("27届-工程师99"))["batch"] == "social"
        st = ps.scan_state("C1")
        assert st["ok"] and st["how"] == "beisen" and not st.get("short")
        # a role gone from the site is closed: the read was whole
        site.rows = site.rows[1:]
        assert (lambda r: (r["found"], r["closed"]))(sc.scan("鹏芯微")) == (24, 1)
        # the site cuts two answers off midway (北森 does, on big lists): asked again, nothing lost
        site.drops = 2
        res = sc.scan("鹏芯微")
        assert (res["found"], res["closed"]) == (24, 0) and not res["errors"]
    finally:
        site.close()


def test_a_site_that_only_looks_like_beisen_stays_with_its_route(hunt, monkeypatch):
    """job.vanchen.com names a 北森 portal, but its list API doesn't answer (500 on 2026-11-05): not read as 北森,
    its route reads it. A site that doesn't answer at all is asked again at the next scan, never written off."""
    site = BeisenSite([role(1)])
    monkeypatch.setenv("STUDIO_BEISEN_DETECT", "on")
    monkeypatch.setattr(beisen, "WAITS", (0, 0, 0))   # a site that never answers is asked a few times, not waited on
    try:
        assert beisen.detect(site.url + "/") is True
        site.srv.RequestHandlerClass.do_POST = lambda self: self._send(500, b"{}", "application/json")
        assert beisen.detect(site.url + "/") is False
        assert beisen.detect("http://127.0.0.1:9/") is None
        assert beisen.detect("https://anything.zhiye.com/campus") is True
        # a scan doesn't keep "can't tell" as "not 北森"
        hunt.add_company({"name": "万辰集团", "sites": [{"url": "http://127.0.0.1:9/"}]})
        sc = Scanner(hunt, Postings(hunt), NoTool(), FakeBrowser({}), lambda: None)
        sc.plan(hunt.company("C1"))
        assert "http://127.0.0.1:9/" not in sc._not_beisen
        sc.beisen_detect = lambda u: True
        assert [s["how"] for s in sc.plan(hunt.company("C1"))] == ["beisen"]
    finally:
        site.close()


def test_a_beisen_role_kept_under_a_routes_link_keeps_it(hunt):
    """The AI's routes linked 北森 roles every which way (/campus/jobs?jobAdId=<number>, /job/detail?jobAdId=<uuid>).
    A role's link is its key: read by the scan now, each keeps the link it has, never closed and opened anew."""
    ps = Postings(hunt)
    base = "https://fox-ess.zhiye.com"
    hunt.add_company({"name": "麦田能源", "sites": [{"url": base + "/", "kind": "campus", "system": "北森"}]})
    ps.merge("C1", [{"title": "电力电子工程师", "url": base + "/campus/jobs?jobAdId=351580001"},
                    {"title": "嵌入式工程师", "url": base + "/job/detail?jobAdId=6e5432f5-1cd4-46e8-9ee9-000000000002"}], how="route")
    sc = Scanner(hunt, ps, NoTool(), FakeBrowser({}), lambda: None)
    sc.beisen_read = lambda url: {"jobs": [beisen.posting(base, role(i)) for i in (1, 2, 3)], "total": 3}
    res = sc.scan("麦田能源")
    assert (res["found"], res["new"], res["closed"]) == (3, 1, 0)
    by = {p["id"]: p["url"] for p in ps.all()}
    assert by == {"P1": base + "/campus/jobs?jobAdId=351580001",
                  "P2": base + "/job/detail?jobAdId=6e5432f5-1cd4-46e8-9ee9-000000000002",
                  "P3": base + "/campus/detail?jobAdId=6e5432f5-1cd4-46e8-9ee9-000000000003"}


def test_a_beisen_portal_with_a_recorded_route_is_read_by_the_scan(hunt):
    """Routes the AI recorded before for 北森 portals (39 companies) give way to the scan's own reader, which
    reads a portal once however many of its addresses the company has (campus, social, its own domain)."""
    ps = Postings(hunt)
    base = "https://novastar.zhiye.com"
    hunt.add_company({"name": "诺瓦星云", "sites": [{"url": base + "/campus/jobs", "kind": "campus"},
                                                   {"url": base + "/social/jobs", "kind": "social"}]})
    browser = FakeBrowser({})
    sc = Scanner(hunt, ps, NoTool(), browser, lambda: None)
    ps.set_scan_state("C1", route={"pages": [{"url": base + "/campus/jobs", "script": "async (h) => ({postings: []})"}],
                                   "sites": [base + "/campus/jobs", base + "/social/jobs"]})
    read = []
    sc.beisen_read = lambda url: read.append(url) or {"jobs": [beisen.posting(base, role(i)) for i in range(5)], "total": 5,
                                                      "portal": "p1"}
    res = sc.scan("诺瓦星云")
    assert res["found"] == 5 and read == [base + "/campus/jobs"] and browser.opened == [] and res["needs"] == ""
    # the AI may not record a route for one: the scan reads it
    r, errs = sc.save_route("诺瓦星云", {"pages": [{"url": base + "/campus/jobs", "script": "async (h) => ({postings: []})"}]})
    assert not r and "beisen reads this list with no route" in errs[0]


def test_a_beisen_portal_that_reads_short_of_its_count_is_not_done(hunt):
    """The site says 24 and 20 came back: the scan says so, and closes nothing."""
    ps = Postings(hunt)
    base = "https://career.pxwsemi.com"
    hunt.add_company({"name": "鹏芯微", "sites": [{"url": base + "/", "system": "北森"}]})
    sc = Scanner(hunt, ps, NoTool(), FakeBrowser({}), lambda: None)
    sc._providers[base + "/"] = "beisen"
    rows = [beisen.posting(base, role(i)) for i in range(24)]
    sc.beisen_read = lambda url: {"jobs": rows, "total": 24}
    assert sc.scan("C1")["short"] is None
    sc.beisen_read = lambda url: {"jobs": rows[:20], "total": 24}
    res = sc.scan("C1")
    assert res["short"] == [20, 24] and res["closed"] == 0 and sum(1 for p in ps.all() if not p["closed"]) == 24


def test_a_beisen_page_that_never_comes_loses_only_itself(hunt, monkeypatch):
    """货拉拉, 2026-11-10: page 6 of join.huolala.cn timed out, and the roles of pages 1 to 5 went with it, while the
    window said "read by mokahr · some pages didn't read". Now the pages that came are kept, nothing is closed, the
    scan says it read 北森, and which site was read only in part; a site read not at all is said as that."""
    site = BeisenSite([role(i) for i in range(25)])
    monkeypatch.setattr(beisen, "PAGE", 10)   # three pages
    monkeypatch.setattr(beisen, "WAITS", (0, 0, 0))
    bad: set[int] = set()
    answer = site.srv.RequestHandlerClass.do_POST

    def do_post(self):
        n = int(self.headers["Content-Length"])
        body = self.rfile.read(n)
        if json.loads(body)["PageIndex"] in bad:
            return self._send(500, b"{}", "application/json")
        self.rfile = __import__("io").BytesIO(body)
        answer(self)
    site.srv.RequestHandlerClass.do_POST = do_post
    try:
        ps = Postings(hunt)
        url = site.url + "/#/"
        hunt.add_company({"name": "货拉拉", "sites": [{"url": url, "kind": "social", "system": "北森"}]})
        sc = Scanner(hunt, ps, NoTool(), FakeBrowser({}), lambda: None)
        sc._providers[url] = "beisen"
        assert sc.scan("货拉拉")["found"] == 25
        bad.add(1)   # the middle page doesn't come
        res = sc.scan("货拉拉")
        assert (res["found"], res["closed"]) == (15, 0) and "page 2" in res["errors"][0], res
        st = sc.live_state(hunt.company("C1"))
        assert st["how"] == "beisen" and st["missed"] == {url: "part"} and st["error"]
        assert sum(1 for p in ps.all() if not p["closed"]) == 25
        bad.add(0)   # its first page doesn't come either: nothing read off it, said as that
        sc.scan("货拉拉")
        assert ps.scan_state("C1")["missed"] == {url: "none"}
        assert sum(1 for p in ps.all() if not p["closed"]) == 25
        bad.clear()   # read whole again: nothing missed
        sc.scan("货拉拉")
        assert not ps.scan_state("C1").get("missed")
    finally:
        site.close()


def test_a_beisen_site_that_hangs_now_and_then_is_read_in_the_time_its_answers_take(hunt, monkeypatch):
    """货拉拉, 2026-11-17: join.huolala.cn answers a page in 3-26 s or hangs. Its 12 pages were read one after another
    and each hung page was waited for to its 97 s timeout before it was asked again: a scan ran 20 minutes and more.
    Now the pages are read a few at a time, and a page with no answer by the site's usual time is asked once more
    beside the first. Here the first request for every page hangs 1.4 s: one after another, unhedged, that is 10 s."""
    import time
    from jobhunt import patience
    site = BeisenSite([role(i) for i in range(70)])
    monkeypatch.setattr(beisen, "PAGE", 10)   # seven pages
    monkeypatch.setattr(beisen, "TIMEOUT", 3)
    monkeypatch.setattr(beisen, "WAITS", (0, 0, 0))
    monkeypatch.setattr(patience, "HEDGE_MIN", 0.2, raising=False)   # the site's usual time: a third of its 3 s timeout
    hung: set[int] = set()
    answer = site.srv.RequestHandlerClass.do_POST

    def do_post(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        n = json.loads(body)["PageIndex"]
        if n not in hung:
            hung.add(n)
            time.sleep(1.4)
        self.rfile = __import__("io").BytesIO(body)
        answer(self)
    site.srv.RequestHandlerClass.do_POST = do_post
    try:
        start = time.time()
        got = beisen.read(site.url + "/")
        took = time.time() - start
        assert len(got["jobs"]) == 70 and got["total"] == 70 and not got.get("failed")
        assert took < 5, took
    finally:
        site.close()


def test_a_scan_says_how_far_it_got_page_by_page(hunt, monkeypatch):
    """User, 2026-11-17: a button that only spins tells the user nothing. While a 北森 list is read, the scan says
    which site, how many of its pages came, the roles read of the list's own count, and a request sent again; once
    the scan is over it says so (None), and the window drops what it showed."""
    import time
    from jobhunt import patience, progress
    site = BeisenSite([role(i) for i in range(30)])
    monkeypatch.setattr(beisen, "PAGE", 10)   # three pages
    monkeypatch.setattr(beisen, "TIMEOUT", 3)
    monkeypatch.setattr(beisen, "WAITS", (0, 0, 0))
    monkeypatch.setattr(patience, "HEDGE_MIN", 0.3)
    gate, hung = threading.Event(), set()
    answer = site.srv.RequestHandlerClass.do_POST

    def do_post(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        n = json.loads(body)["PageIndex"]
        if n == 2:
            gate.wait(10)        # the last page waits: the scan is seen half-way
        elif n == 1 and n not in hung:
            hung.add(n)
            time.sleep(2)        # page 2 hangs once: sent again beside it
        self.rfile = __import__("io").BytesIO(body)
        answer(self)
    site.srv.RequestHandlerClass.do_POST = do_post
    try:
        ps = Postings(hunt)
        url = site.url + "/#/"
        hunt.add_company({"name": "货拉拉", "sites": [{"url": url, "kind": "social", "system": "北森"}]})
        sc = Scanner(hunt, ps, NoTool(), FakeBrowser({}), lambda: None)
        sc._providers[url] = "beisen"
        told: list[dict] = []
        sc.tell_progress = told.append
        again: list[int] = []
        real_again = progress.again
        monkeypatch.setattr(progress, "again", lambda u, n: (again.append(n), real_again(u, n)))
        res: list[dict] = []
        th = threading.Thread(target=lambda: res.append(sc.scan("货拉拉")))
        th.start()
        end = time.time() + 10
        while time.time() < end and not ((sc.progress_of("C1") or {}).get("sites") or [{}])[0].get("done", 0) >= 2:
            time.sleep(0.05)
        p = sc.progress_of("C1")
        s = p["sites"][0]
        assert (s["host"], s["system"], s["pages"], s["done"], s["rows"], s["total"]) == ("127.0.0.1", "beisen", 3, 2, 20, 30), p
        assert p["started"] and 2 in again                     # page 2 was asked a second time
        assert sc.progress_all() == {"C1": p}
        gate.set()
        th.join(15)
        assert res[0]["found"] == 30 and sc.progress_of("C1") is None
        time.sleep(PROGRESS_WAIT)
        assert told and told[-1] == {"C1": None}               # told the scan is over
        assert any((x.get("C1") or {}).get("sites") for x in told)
    finally:
        gate.set()
        site.close()


PROGRESS_WAIT = 1.2


def test_pages_asked_again_side_by_side_say_the_most_of_them():
    """join.huolala.cn, 2026-11-17: three pages read side by side each sent their own "asked again", and the window
    said attempt 6, then 4, then 5. Each request's count is kept apart and the most still waiting is said."""
    from jobhunt import progress
    url = "http://127.0.0.1:9/#/"
    progress.watch(url, "beisen", lambda: None)
    go = [threading.Event() for _ in range(3)]
    done = [threading.Event() for _ in range(3)]
    try:
        def page(i: int, sent: int) -> None:
            progress.again(url, sent)
            done[i].set()
            go[i].wait(5)
            progress.answered(url)
            done[i].clear()
            done[i].set()
        for i, sent in enumerate((4, 2, 3)):
            threading.Thread(target=page, args=(i, sent), daemon=True).start()
            done[i].wait(5)
        assert progress.snapshot([url])[0]["again"] == 4
        done[0].clear(); go[0].set(); done[0].wait(5)
        assert progress.snapshot([url])[0]["again"] == 3       # page 1 answered: the most of the others
        for i in (1, 2):
            done[i].clear(); go[i].set(); done[i].wait(5)
        assert progress.snapshot([url])[0]["again"] is None and "_slow" not in progress.snapshot([url])[0]
    finally:
        for g in go:
            g.set()
        progress.unwatch(url)


def test_a_request_with_no_answer_yet_is_sent_once_more_beside_it(monkeypatch):
    """patience.ask: the first answer of two is used; a hedge is one of the tries; every try failing raises the last."""
    import threading
    import time
    from jobhunt import patience
    monkeypatch.setattr(patience, "HEDGE_MIN", 0.1, raising=False)
    url, p = "http://127.0.0.1:9/list", patience.Patience(0.6, 3, (0,))
    hang, calls = threading.Event(), []

    def call(timeout):
        calls.append(timeout)
        if len(calls) == 1:
            hang.wait(5)   # the first request hangs
            return "late"
        return "second"
    start = time.time()
    assert patience.ask(url, call, p, net=(OSError,)) == "second"
    assert time.time() - start < 3 and len(calls) == 2   # well under the 5 s the first request hangs
    hang.set()

    calls.clear()

    def fails(timeout):
        calls.append(timeout)
        raise OSError(f"reset {len(calls)}")
    try:
        patience.ask(url, fails, p, net=(OSError,))
        raise AssertionError("no error")
    except OSError as e:
        assert str(e) == "reset 3" and len(calls) == 3


def test_the_wait_grows_with_distance_and_with_how_slow_a_site_was(tmp_path, monkeypatch):
    """User, 2026-11-11: patience by how far the user is, the Great Firewall above all. Each reader's own numbers
    are what a near site gets; across the firewall, and for a site that answered slowly before, it waits longer,
    and a restart remembers."""
    from jobhunt import patience
    patience.use(tmp_path / "net.json")
    monkeypatch.setattr(patience, "_home", "")       # the user in Australia
    near, cn = "https://careers.example.com/jobs", "https://join.huolala.cn/#/"
    assert patience.of(near, 60, 4, (3, 10)) == patience.Patience(60, 4, (3, 10))
    assert patience.of(cn, 60, 4, (3, 10)) == patience.Patience(90, 6, (3, 10, 20, 40))
    assert patience.of("https://career.pxwsemi.com/", 60, 4, cn=True).tries == 6   # 北森 on its own domain
    monkeypatch.setattr(patience, "_home", "cn")     # the user in China: its sites are near, the others far
    assert patience.of(cn, 60, 4).timeout == 60 and patience.of(near, 60, 4).timeout == 90
    monkeypatch.setattr(patience, "_home", "")
    patience.took(cn, 28.0)                         # answered after 28 s once: waited for three times that
    patience.missed(cn)                             # and didn't answer lately: two more tries
    patience.use(tmp_path / "net.json")             # the window restarted
    assert (patience.of(cn, 60, 4).timeout, patience.of(cn, 60, 4).tries) == (90, 8)
    patience.took(cn, 70.0)
    assert patience.of(cn, 60, 4).timeout == 210
    patience.took(cn, 500.0)
    assert patience.of(cn, 60, 4).timeout == patience.MAX_WAIT
    assert patience.of("http://127.0.0.1:9/", 60, 4, cn=True).tries == 4   # a test's own site is never far
    patience.use(None)


def test_the_beisen_check_is_as_patient_as_a_read(hunt, monkeypatch):
    """join.huolala.cn, 2026-11-11: the check that a site is on 北森 had 15 s and one try, and the site (19-28 s
    from Australia) was marked "can't be scanned: the AI has to learn it" after every restart. It now gets the
    tries a read gets, and what it found is kept, so a restart doesn't ask a slow site from scratch."""
    site = BeisenSite([role(1)])
    monkeypatch.setattr(beisen, "WAITS", (0, 0, 0))
    monkeypatch.setenv("STUDIO_BEISEN_DETECT", "on")
    try:
        site.drops = 1   # the first answer is cut off: asked again, not "nobody knows"
        assert beisen.detect(site.url + "/") is True
    finally:
        site.close()
    url = "https://join.huolala.example/#/"
    hunt.add_company({"name": "货拉拉", "sites": [{"url": url, "kind": "social"}]})
    sc = Scanner(hunt, Postings(hunt), NoTool(), FakeBrowser({}), lambda: None)
    sc.beisen_detect = lambda u: True
    assert [s["how"] for s in sc.plan(hunt.company("C1"))] == ["beisen"]
    again = Scanner(hunt, Postings(hunt), NoTool(), FakeBrowser({}), lambda: None)   # the window restarted
    again.beisen_detect = again.feishu_detect = lambda u: None                      # and the site is slow today
    assert [s["how"] for s in again.plan(hunt.company("C1"))] == ["beisen"]


def test_a_site_that_doesnt_answer_the_check_is_never_sent_to_the_ai(hunt):
    """No answer to "which system reads you?" is "nobody knows yet": the scan says the site didn't connect and asks
    again next time. It never says the AI has to learn it, never offers that, and closes none of its roles."""
    ps = Postings(hunt)
    url = "https://join.huolala.example/#/"
    hunt.add_company({"name": "货拉拉", "sites": [{"url": url, "kind": "social"}]})
    ps.merge("C1", [{"title": "海外销售岗", "url": "https://join.huolala.example/social/detail?jobAdId=1"}], how="beisen")
    sc = Scanner(hunt, ps, NoTool(), FakeBrowser({}), lambda: None)
    sc.beisen_detect = sc.feishu_detect = lambda u: None
    res = sc.scan("货拉拉")
    assert res["needs"] != "claude" and not res.get("unrouted"), res
    st = sc.live_state(hunt.company("C1"))
    assert st["missed"] == {url: "unreached"} and st.get("needs") != "claude"
    assert sc.site_status(hunt.company("C1")) == {url: ""}
    assert [bool(p["closed"]) for p in ps.all()] == [False]
    sc.beisen_detect = lambda u: True                 # it answers next time: read, and nothing is missed
    sc.beisen_read = lambda u: {"jobs": [beisen.posting("https://join.huolala.example", role(1))], "total": 1}
    res = sc.scan("货拉拉")
    assert res["found"] == 1 and not ps.scan_state("C1").get("missed"), res


def test_a_site_that_refuses_the_check_is_asked_once_and_said_as_refused(monkeypatch):
    """nsbd.cn, 2026-11-18: it answers 405 to every address outside mainland China. The 北森 check took that for no
    answer, tried it six times and waited 228 s, and the window said the site didn't answer. It is asked once now."""
    gets = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            gets.append(self.path)
            self.send_response(405)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("STUDIO_BEISEN_DETECT", "on")
    monkeypatch.setattr(beisen, "WAITS", (5, 5, 5))   # a retry would be seen as time
    try:
        start = time.time()
        with pytest.raises(patience.Refused) as e:
            beisen.detect(f"http://127.0.0.1:{srv.server_port}/")
        assert e.value.code == 405 and len(gets) == 1 and time.time() - start < 4, (gets, time.time() - start)
    finally:
        srv.shutdown()


def test_a_refusing_site_is_said_as_refused_and_asked_again_next_scan(hunt):
    """Said as turned away (with its code), not as "didn't answer"; no other system is asked of it or marked as not
    reading it, so a scan once the site lets the user in (an accelerator turned on) finds what reads it."""
    ps = Postings(hunt)
    url = "https://www.nsbd.example/"
    hunt.add_company({"name": "南水北调中线", "sites": [{"url": url, "kind": "campus"}]})
    sc = Scanner(hunt, ps, NoTool(), FakeBrowser({}), lambda: None)
    asked = []

    def refuse(u):
        raise patience.Refused(u, 405)
    sc.beisen_detect = refuse
    sc.feishu_detect = sc.alitalent_detect = lambda u: asked.append(u) or False
    res = sc.scan("南水北调中线")
    assert res["needs"] != "claude" and "HTTP 405" in res["error"] and "didn't answer" not in res["error"], res
    assert asked == [] and sc.live_state(hunt.company("C1"))["missed"] == {url: "refused"}
    assert sc.site_status(hunt.company("C1")) == {url: ""}
    sc.beisen_detect = lambda u: True                 # let in next time: read, and nothing is missed
    sc.beisen_read = lambda u: {"jobs": [beisen.posting("https://www.nsbd.example", role(1))], "total": 1}
    res = sc.scan("南水北调中线")
    assert res["found"] == 1 and not ps.scan_state("C1").get("missed"), res


def test_each_scan_reads_the_system_proxy_again(hunt, monkeypatch):
    """urllib reads the proxy once, on its first request: an accelerator into mainland China turned on after the
    window opened was never used, and nsbd.cn went on refusing the scan (2026-11-18)."""
    hunt.add_company({"name": "南水北调中线", "sites": [{"url": "https://www.nsbd.example/", "kind": "campus"}]})
    sc = Scanner(hunt, Postings(hunt), NoTool(), FakeBrowser({}), lambda: None)
    sc.beisen_detect = sc.feishu_detect = sc.alitalent_detect = lambda u: None
    old = urllib.request._opener
    try:
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")   # Windows: names ignore case, so one is enough
        sc.scan("南水北调中线")
        proxies = [h.proxies for h in urllib.request._opener.handlers if isinstance(h, urllib.request.ProxyHandler)]
        assert proxies and proxies[0].get("https") == "http://127.0.0.1:9", proxies
    finally:
        urllib.request.install_opener(old)


def test_a_route_is_tried_before_it_is_kept(hunt):
    """A route is run once before it is kept: one that reads no roles, or fewer than its site says, goes back to
    the AI with why, and the company keeps the route it had."""
    ps = Postings(hunt)
    url = "https://careers.xinghe.example/campus/jobs"
    hunt.add_company({"name": "星河科技", "site": url})
    rows = [{"title": f"岗位 {i}", "url": f"{url}/{i}"} for i in range(24)]
    browser = FakeBrowser({url: {"total": 24, "postings": rows[:20]}})
    sc = Scanner(hunt, ps, NoTool(), browser, lambda: None)
    sc.empty_wait = 0
    sc._providers[url] = None
    script = {"pages": [{"url": url, "script": "async (h) => ({total, postings})"}]}
    r, errs = sc.save_route("星河科技", script)
    assert not r and "read 20 different roles and the site says it lists 24. Nothing was kept" in errs[0]
    assert ps.route("C1") is None and ps.all() == []
    browser.pages[url] = {"total": 24, "postings": []}
    r, errs = sc.save_route("星河科技", script)
    assert not r and "read no roles" in errs[0] and ps.route("C1") is None
    # one that reads them all is kept, and the scan right after uses what it just read: the site isn't read twice
    browser.pages[url] = {"total": 24, "postings": rows}
    browser.opened = []
    r, errs = sc.save_route("星河科技", script)
    assert r and not errs and browser.opened == [url]
    res = sc.scan("星河科技", just_tried=True)
    assert res["found"] == 24 and browser.opened == [url]
    # a later, worse version never replaces it
    browser.pages[url] = {"total": 24, "postings": rows[:3]}
    assert sc.save_route("星河科技", {"pages": [{"url": url, "script": "async (h) => 'v2'"}]})[1]
    assert ps.route("C1")["pages"] == script["pages"]


def test_a_list_that_shows_late_is_read_again_before_the_route_counts_as_broken(hunt):
    """鹏芯微's page draws its list a while after it loads: one scan read 20 roles, the next none, and the window
    said the site had probably changed. A page that reads no roles is read once more, a while later; a route that
    still reads none says what happened, never that the site changed."""
    ps = Postings(hunt)
    url = "https://careers.xinghe.example/campus/jobs"
    hunt.add_company({"name": "星河科技", "site": url})
    rows = [{"title": "服务端研发工程师", "url": url + "/1"}]
    answers = iter([{"postings": rows}, {"postings": []}, {"postings": rows}, {"postings": []}, {"postings": []}])
    browser = FakeBrowser({})
    browser.read_page = lambda u, s, timeout=60.0: next(answers)
    sc = Scanner(hunt, ps, NoTool(), browser, lambda: None)
    sc.empty_wait = 0
    sc._providers[url] = None
    assert not sc.save_route("星河科技", {"pages": [{"url": url, "script": "async (h) => ({postings})"}]})[1]
    res = sc.scan("星河科技")                      # none at first, then the list was there
    assert res["found"] == 1 and not res["errors"] and not ps.all()[0]["closed"]
    res = sc.scan("星河科技")                      # none twice: the route's trouble, said as it is
    # in the interface's language (the suite runs in Chinese, a test run alone may not)
    said = t("the route's pages opened but its scripts read no roles on {pages}, twice, a while apart: the list may "
             "not show yet when they read it, or they read the wrong part of the page", pages=url)
    assert res["route_broken"] and res["error"] == said
    assert not ps.all()[0]["closed"]
