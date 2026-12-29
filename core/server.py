"""Tiny HTTP app on the standard library: JSON routes, static files, SSE.

Deliberately dependency-free so a Skill can ship its UI and start with one
`python` command on any machine that has Claude Code.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import queue
import re
import socket
import threading
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from .events import EventBus

# a static file whose name carries a hash of its content ("03-1a2b3c4d5e.woff2") never changes under that
# name: the browser keeps it without asking again (each ask is a round trip through this Python server)
IMMUTABLE_NAME = re.compile(r"-[0-9a-f]{10}\.(woff2|woff|ttf|png|svg)$")
IMMUTABLE_CACHE = "public, max-age=31536000, immutable"


class HttpError(Exception):
    def __init__(self, status: int, message: str, data: Any = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.data = data


class Request:
    def __init__(self, method: str, path: str, query: dict, params: dict, body: bytes, headers: Any = None):
        self.method = method
        self.headers = headers if headers is not None else {}
        self.path = path
        self.query = query
        self.params = params
        self.body = body

    def json(self) -> Any:
        if not self.body:
            return {}
        try:
            return json.loads(self.body.decode("utf-8"))
        except ValueError as e:
            raise HttpError(400, f"invalid JSON: {e}")


# file types from Python's own table, never the Windows registry: reading the registry made the first file the
# window asked for wait 0.4 s on every start (2026-11-13), and a registry can call .js text/plain
def _own_types() -> mimetypes.MimeTypes:
    """MimeTypes() itself reads the registry while the module isn't set up yet, 0.33 s of every start: it is told it is."""
    had, mimetypes.inited = mimetypes.inited, True
    try:
        return mimetypes.MimeTypes()
    finally:
        mimetypes.inited = had


MIME = _own_types()
for _ext, _type in ((".woff2", "font/woff2"), (".woff", "font/woff"), (".ttf", "font/ttf"), (".otf", "font/otf"),
                   (".avif", "image/avif"), (".mjs", "text/javascript"), (".map", "application/json")):
    MIME.add_type(_type, _ext)


def guess_type(name: str) -> str | None:
    return MIME.guess_type(name)[0]


class FileResponse:
    def __init__(self, path: Path, content_type: str | None = None):
        self.path = path
        self.content_type = content_type or guess_type(str(path)) or "application/octet-stream"


class TextResponse:
    """Generated text (not a file, not JSON), e.g. a script built per request."""

    def __init__(self, text: str, content_type: str = "text/plain"):
        self.data = text.encode("utf-8")
        self.content_type = content_type


class BytesResponse:
    """Bytes held in memory, such as a picture not saved anywhere yet."""
    def __init__(self, data: bytes, content_type: str = "application/octet-stream"):
        self.data = data
        self.content_type = content_type


Handler = Callable[[Request], Any]


class App:
    def __init__(self, static_dir: Path | None = None):
        self.routes: list[tuple[str, re.Pattern, Handler]] = []
        self.static_dir = static_dir
        self.bus = EventBus()
        # set to another App to hand it every request from now on (switching what the server
        # works on without closing the port or the window)
        self.forward: App | None = None

    def route(self, method: str, pattern: str) -> Callable[[Handler], Handler]:
        """Register a handler. `{name}` in the pattern captures one path segment."""
        regex = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")

        def deco(fn: Handler) -> Handler:
            self.routes.append((method, regex, fn))
            return fn

        return deco

    # ---- serving -------------------------------------------------------
    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        root = self

        class _H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:  # keep the console quiet
                pass

            def _send_json(self, status: int, obj: Any, *, tag: bool = False) -> None:
                data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                # `tag`: an answer to a GET carries a fingerprint of itself; asked again with it (If-None-Match),
                # an unchanged answer is an empty 304: the window keeps what it has and draws nothing anew
                # (Applying's overview: 21 MB for 5,000 companies, fetched on every change anywhere, 2026-11-13)
                etag = f'"{hashlib.blake2b(data, digest_size=12).hexdigest()}"' if tag and status == 200 else ""
                if etag and self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                if etag:
                    self.send_header("ETag", etag)
                self.end_headers()
                self.wfile.write(data)

            def _send_file(self, fr: FileResponse) -> None:
                # no-cache + ETag: the browser asks every time (an edited file shows at once) but an
                # unchanged one comes back as an empty 304 instead of being read and sent again
                try:
                    st = fr.path.stat()
                except OSError:
                    self._send_json(404, {"error": "not found"})
                    return
                etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
                cache = IMMUTABLE_CACHE if IMMUTABLE_NAME.search(fr.path.name) else "no-cache"
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.send_header("Cache-Control", cache)
                    self.end_headers()
                    return
                try:
                    data = fr.path.read_bytes()
                except OSError:
                    self._send_json(404, {"error": "not found"})
                    return
                ctype = fr.content_type
                if ctype.startswith("text/") or ctype in ("application/javascript",):
                    ctype += "; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", cache)
                self.send_header("ETag", etag)
                self.end_headers()
                self.wfile.write(data)

            def _sse(self) -> None:
                app = root.forward or root
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = app.bus.subscribe()
                try:
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    while True:
                        try:
                            event, payload = q.get(timeout=15)
                            msg = f"event: {event}\ndata: {payload}\n\n"
                        except queue.Empty:
                            msg = ": ping\n\n"
                        self.wfile.write(msg.encode("utf-8"))
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    app.bus.unsubscribe(q)
                    self.close_connection = True

            def _dispatch(self, method: str) -> None:
                url = urlparse(self.path)
                path = unquote(url.path)
                if method == "GET" and path == "/api/events":
                    self._sse()
                    return
                app = root.forward or root
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                for m, regex, fn in app.routes:
                    if m != method:
                        continue
                    match = regex.match(path)
                    if not match:
                        continue
                    req = Request(method, path, parse_qs(url.query), match.groupdict(), body, self.headers)
                    try:
                        result = fn(req)
                    except HttpError as e:
                        self._send_json(e.status, {"error": e.message, "data": e.data})
                        return
                    except Exception as e:  # surface bugs to the UI instead of hanging
                        traceback.print_exc()
                        self._send_json(500, {"error": f"{type(e).__name__}: {e}"})
                        return
                    if isinstance(result, FileResponse):
                        self._send_file(result)
                    elif isinstance(result, (TextResponse, BytesResponse)):
                        self.send_response(200)
                        self.send_header("Content-Type", result.content_type + ("; charset=utf-8" if isinstance(result, TextResponse) else ""))
                        self.send_header("Content-Length", str(len(result.data)))
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(result.data)
                    else:
                        self._send_json(200, result if result is not None else {"ok": True}, tag=method == "GET")
                    return
                if method == "GET" and app.static_dir is not None:
                    rel = path.lstrip("/") or "index.html"
                    target = (app.static_dir / rel).resolve()
                    if app.static_dir.resolve() in target.parents and target.is_file():
                        self._send_file(FileResponse(target))
                        return
                self._send_json(404, {"error": f"no route for {method} {path}"})

            def do_GET(self) -> None:
                self._dispatch("GET")

            def do_POST(self) -> None:
                self._dispatch("POST")

            def do_PUT(self) -> None:
                self._dispatch("PUT")

            def do_DELETE(self) -> None:
                self._dispatch("DELETE")

        return _H

    def bind(self, host: str = "127.0.0.1", port: int = 8765) -> tuple[ThreadingHTTPServer, str]:
        port = find_free_port(host, port)

        class _Server(ThreadingHTTPServer):
            # on Windows SO_REUSEADDR lets two servers share a port; never want that
            allow_reuse_address = os.name != "nt"
            # the page asks for a dozen scripts at once; the default backlog of 5 made Windows refuse some of
            # them (ERR_CONNECTION_REFUSED), and a page missing a script does nothing when clicked
            request_queue_size = 128

            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self.live: set = set()
                self.live_lock = threading.Lock()

            def process_request(self, request, client_address):
                with self.live_lock:
                    self.live.add(request)
                super().process_request(request, client_address)

            def shutdown_request(self, request):
                with self.live_lock:
                    self.live.discard(request)
                super().shutdown_request(request)

            def stop(self):
                """Stop accepting AND drop keep-alive connections (shutdown() alone leaves them serving)."""
                self.shutdown()
                self.server_close()
                with self.live_lock:
                    conns = list(self.live)
                for sock in conns:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    try:
                        sock.close()
                    except OSError:
                        pass

            def handle_error(self, request, client_address):
                # a tab reloading mid-request is normal; don't spray tracebacks for it
                import sys
                if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
                    return
                super().handle_error(request, client_address)

        httpd = _Server((host, port), self._make_handler())
        httpd.daemon_threads = True
        self.httpd = httpd
        return httpd, f"http://{host}:{port}/"

    def stop_soon(self) -> None:
        """End serve() from a request's own thread: the answer goes out first, then the loop stops."""
        httpd = getattr(self, "httpd", None)
        if httpd:
            threading.Timer(0.2, httpd.shutdown).start()

    def start_background(self, host: str = "127.0.0.1", port: int = 8765) -> tuple[ThreadingHTTPServer, str]:
        """Serve from a daemon thread (for native-window mode); call httpd.shutdown() to stop."""
        httpd, url = self.bind(host, port)
        threading.Thread(target=httpd.serve_forever, name="http", daemon=True).start()
        return httpd, url

    def serve(self, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True,
              on_ready: Callable[[str], None] | None = None, on_exit: Callable[[], None] | None = None) -> None:
        httpd, url = self.bind(host, port)
        print(f"  UI running at {url}  (Ctrl+C to stop)", flush=True)
        if on_ready:
            on_ready(url)
        if open_browser:
            threading.Timer(0.6, lambda: webbrowser.open(url)).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n  stopped.")
        finally:
            httpd.server_close()
            if on_exit:
                on_exit()


def answers(url: str, wait: float = 0.3) -> bool:
    """Whether anything listens at `url` (this computer). Windows retries a refused connection for two seconds, so a
    server.json left by a window that was ended from outside held up every next start by 1.6 s (2026-12-29)."""
    parts = urlparse(url)
    try:
        with socket.create_connection((parts.hostname or "127.0.0.1", parts.port or 80), timeout=wait):
            return True
    except OSError:
        return False


def running_instance(state_file: Path, expect: dict) -> str | None:
    """URL of a live server recorded in `state_file` whose /api/instance matches `expect`."""
    import urllib.request

    try:
        info = json.loads(state_file.read_text(encoding="utf-8"))
        url = info["url"]
        if not answers(url):
            return None
        with urllib.request.urlopen(url + "api/instance", timeout=1.5) as r:
            live = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError, KeyError):
        return None
    return url if all(live.get(k) == v for k, v in expect.items()) else None


def find_free_port(host: str, start: int, tries: int = 100) -> int:
    """Ports are plentiful: if the preferred one is taken, just take the next."""
    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]
