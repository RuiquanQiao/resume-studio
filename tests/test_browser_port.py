"""A DevTools port left by a browser long gone (core/browser.py ManagedBrowser._live_port)."""
from __future__ import annotations

import socket
import threading

from core.browser import ManagedBrowser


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
