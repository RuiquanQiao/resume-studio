"""One visit at a time on a site the user is on (core/browser.py `user_tab_on`).

A careers site on wecruit (2026-12-18): the user signed in, and a moment later a check for updates read the site in a tab of
its own; at the user's next click the site said they were signed out. Recruiting systems like it hand out a new
session token at each fresh visit and keep it per tab, so the token in the user's tab was no longer the valid one.
The fake site here does the same: a page load with no token of its own (a new tab) is a new visit and gets a new
token, and every other token stops working.
"""
from __future__ import annotations

import http.server
import json
import threading
import time
from pathlib import Path

import pytest

from conftest import headless_shell
from core.browser import ManagedBrowser, UserOnSite

APP = """<!doctype html><title>app</title><body>
<script>
async function who() {
  const r = await fetch('/api/whoami', { headers: { 'X-Token': sessionStorage.tok || '' } });
  const j = await r.json();
  if (j.token) sessionStorage.tok = j.token;
  document.body.dataset.state = j.ok ? 'in' : 'out';
  return j.ok;
}
window.ready = who();
</script></body>"""


class Site(http.server.ThreadingHTTPServer):
    current = 0   # the one token that still works
    issued = 0


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        s: Site = self.server   # type: ignore[assignment]
        if self.path.startswith("/api/whoami"):
            tok = self.headers.get("X-Token") or ""
            if not tok:   # a fresh visit: a new token, and the one before stops working
                s.issued += 1
                s.current = s.issued
                body = {"ok": True, "token": str(s.current)}
            else:
                body = {"ok": tok == str(s.current)}
            data = json.dumps(body).encode()
            ctype = "application/json"
        else:
            data, ctype = APP.encode(), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def site():
    srv = Site(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def browser(tmp_path: Path, monkeypatch):
    shell = headless_shell()   # no window of its own: nothing shows in Alt+Tab while the test runs
    monkeypatch.setenv("RESUME_STUDIO_BROWSER", str(shell) if shell else "msedge")
    b = ManagedBrowser(tmp_path / "profiles", tmp_path / "browser.log", pace=0)
    b.ensure()
    b.shown = True   # as with a window, which the tests' browser never gets
    yield b
    b.stop()


def in_page(b: ManagedBrowser, expression: str):
    """The page's own scripts' answer (a read script runs in a world of its own, where they can't be seen)."""
    with b._page():
        r = b._send("Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True}, timeout=15)
    return (r.get("result") or {}).get("value")


def user_still_in(b: ManagedBrowser) -> bool:
    """The user clicks on in their own page: does the site still know them?"""
    with b.acting(None):
        return in_page(b, "who()") is True


def test_work_on_the_users_site_goes_to_their_page_and_keeps_them_signed_in(site, browser):
    srv, base = site
    b = browser
    with b.acting(None):   # the user opens the site and signs in (their page gets its token)
        b.open(base + "/account")
        assert in_page(b, "window.ready") is True
    assert b.user_tab_on(base + "/resume") == b.tab_of[None]
    assert b.user_tab_on("https://example.com/") is None
    before = set(b.pages)
    with b.acting("check:site"):   # a check for updates reads the résumé pages
        b.open(base + "/resume", new_tab=True)
        assert in_page(b, "window.ready") is True
    assert user_still_in(b), "the user was signed out by the check's visit"
    assert set(b.pages) == before                              # no second tab on the site
    assert b.tab_of["check:site"] == b.tab_of[None]
    b.give_back("check:site")
    assert "check:site" not in b.tab_of
    with b.acting(None):
        assert b.here()["url"] == base + "/account"            # their page is where they were
    assert user_still_in(b)                                    # and they are still signed in
    assert srv.issued == 1


def test_reads_nobody_watches_wait_for_the_user_to_leave_the_site(site, browser):
    srv, base = site
    b = browser
    with b.acting(None):
        b.open(base + "/account")
        in_page(b, "window.ready")
    with pytest.raises(UserOnSite):   # a posting read the user asked for: not now, and it says why
        b.read_pages(base + "/job/1", ["async () => document.title"], wait_user=False)
    got: list = []
    t = threading.Thread(target=lambda: got.append(b.read_pages(base + "/job/1", ["async () => document.title"])))
    t.start()   # a scan: waits
    time.sleep(3)
    assert t.is_alive() and not got and srv.issued == 1
    with b.acting(None):
        b.open("about:blank")   # the user leaves the site
    t.join(30)
    assert got == [["app"]]


def test_a_sign_in_watch_asks_the_site_only_when_the_page_changed():
    from autofill.signin import Judge

    class Checks:
        def find(self, url, site):
            return {"script": "async () => ({signed_in: true})"}

    class B:
        calls = 0

        def run_script(self, script, timeout=10):
            B.calls += 1
            return {"signed_in": True}

        class handoff:
            @staticmethod
            def exempt():
                import contextlib
                return contextlib.nullcontext()

    j = Judge(B(), Checks())
    assert j(None, "https://wecruit.hotjob.cn/SU1/pb/account.html")[0] is True and B.calls == 1
    assert j(None, "https://wecruit.hotjob.cn/SU1/pb/account.html", ask=False)[0] is None and B.calls == 1
    assert j(None, "https://wecruit.hotjob.cn/login.html", ask=False)[0] is False   # the address still tells
