"""A DevTools port left by a browser long gone (core/browser.py ManagedBrowser._live_port)."""
from __future__ import annotations

import socket
import threading

import pytest

from core import browser as browser_mod
from core.browser import BrowserError, ManagedBrowser


class FakeClock:
    """time.time/time.sleep for core.browser alone: a wait of minutes runs in an instant."""

    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, s):
        self.now += s


class FakeProc:
    def __init__(self, clock, exits_at=None):
        self.clock, self.exits_at = clock, exits_at

    def poll(self):
        return 1 if self.exits_at is not None and self.clock.now >= self.exits_at else None


def slow_start(monkeypatch, tmp_path, port_at, exits_at=None):
    clock = FakeClock()
    monkeypatch.setattr(browser_mod, "time", clock)
    b = ManagedBrowser(tmp_path / "browser", tmp_path / "browser.log")
    b.proc = FakeProc(clock, exits_at)
    start = clock.now
    monkeypatch.setattr(b, "_live_port", lambda _f: 9222 if clock.now - start >= port_at else None)
    return b, clock, start


def test_a_slow_first_start_is_waited_for_while_the_browser_is_starting(monkeypatch, tmp_path):
    """CI, 2026-12-03: Chrome on a fresh profile, on a runner busy with other tests' browsers, took more than 25 s to
    open its port, and the fixed 25 s wait called the start failed (the next start took 15 s)."""
    b, _clock, _start = slow_start(monkeypatch, tmp_path, port_at=40)
    assert b._wait_port(tmp_path / "DevToolsActivePort") == 9222


def test_a_browser_that_closed_right_after_starting_still_fails_soon(monkeypatch, tmp_path):
    b, clock, start = slow_start(monkeypatch, tmp_path, port_at=10**6, exits_at=1000.0 + 2)
    with pytest.raises(BrowserError, match="closed right after starting"):
        b._wait_port(tmp_path / "DevToolsActivePort")
    assert clock.now - start < 15


def test_a_browser_that_never_opens_its_port_fails_in_the_end(monkeypatch, tmp_path):
    b, clock, start = slow_start(monkeypatch, tmp_path, port_at=10**6)
    with pytest.raises(BrowserError, match="in time"):
        b._wait_port(tmp_path / "DevToolsActivePort")
    assert clock.now - start <= 125


def test_a_stale_port_taken_by_something_else_reads_as_no_browser(tmp_path):
    """CI, 2026-12-02: the port in an old DevToolsActivePort belonged to another program by then, which answered with
    a line that isn't HTTP; the check raised http.client.BadStatusLine and the browser never started."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def garble():
        conn, _ = srv.accept()
        conn.recv(4096)
        conn.sendall(b"GET /json/version HTTP/1.1\r\n\r\n")   # not an answer at all
        conn.close()
    threading.Thread(target=garble, daemon=True).start()
    port_file = tmp_path / "DevToolsActivePort"
    port_file.write_text(f"{port}\n/devtools/browser/x", encoding="utf-8")
    b = ManagedBrowser(tmp_path / "browser", tmp_path / "browser.log")
    try:
        assert b._live_port(port_file) is None
    finally:
        srv.close()


@pytest.mark.parametrize("closes, starts", [(1, 2), (2, 2)])
def test_a_browser_that_handed_over_to_one_still_closing_is_started_once_more(monkeypatch, tmp_path, closes, starts):
    """CI, 2026-12-29: the one just closed was still going; the new one gave its address to it and exited."""
    b = ManagedBrowser(tmp_path / "browser", tmp_path / "browser.log")
    launched = []
    monkeypatch.setattr(browser_mod, "find_browser", lambda prefer: ("msedge", "msedge.exe"))
    monkeypatch.setattr(b, "_live_port", lambda f: None)
    monkeypatch.setattr(b, "_wait_free", lambda profile, timeout=0: True)
    monkeypatch.setattr(b, "_launch", lambda *a: launched.append(a))

    def port(_f):
        if len(launched) <= closes:
            raise browser_mod.ClosedAtStart("Microsoft Edge closed right after starting")
        return 9222

    monkeypatch.setattr(b, "_wait_port", port)
    monkeypatch.setattr(b, "_connect", lambda p: (_ for _ in ()).throw(BrowserError("connected")))   # far enough
    with pytest.raises(BrowserError, match="connected" if closes < starts else "closed right after starting"):
        b.ensure()
    assert len(launched) == starts
