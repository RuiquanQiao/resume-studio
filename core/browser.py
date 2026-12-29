"""The browser Resume Studio drives: a real Chrome (or Edge) with a profile of its own.

No extension. Resume Studio starts the browser with `--remote-debugging-port` and talks to it over
the DevTools protocol (core/cdp.py), the way Playwright does. Since Chrome 136 the debugging port is
refused on the user's everyday profile, so this browser always has its own `--user-data-dir`
(in `~/.resume-studio/browser/`): the user signs in to each site there once and stays signed in.

What it offers is what an agent needs to work on a page it has never seen: a snapshot of the whole
document (not just what is on screen; see snapshot.js) with a ref for every control, and clicks,
typing and keys that arrive as real input events (`isTrusted`), so sites built on React or Vue hear
them like a person's. Nothing here submits anything by itself; callers decide what to do.
"""
from __future__ import annotations

import base64
import contextlib
import http.client
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import dpapi
from .cdp import CdpError, Connection, version_info
from .i18n import t
from core.atomic import replace as atomic_replace

SNAPSHOT_JS = (Path(__file__).with_name("snapshot.js")).read_text(encoding="utf-8")
WORLD = "resume-studio"
CLOSE_WARNING = 15.0   # seconds the window offers to keep a browser open before it closes itself
MAX_TABS = 8            # past this, work takes a tab whose work is done instead of opening yet another


class BrowserError(Exception):
    """Something the caller (and the user) should read."""


class ClosedAtStart(BrowserError):
    """The browser just started is gone before it opened its port."""


class UserHasControl(BrowserError):
    """A command on a tab that is the user's now (they took it over, or they are signing in): core/handoff.py.
    A BrowserError, so every caller that handles one stops cleanly (a recipe replay reports the change failed);
    the text says what the AI runs instead."""

    def __init__(self, mode: str, text: str):
        super().__init__(text)
        self.mode = mode


class PageNotOpened(BrowserError):
    """The page didn't open at all (no answer in time, the connection failed): the network, not the page, so
    trying again later can work."""


class UserOnSite(PageNotOpened):
    """Not read now: the user has the site open in the browser, and a second visit there may sign them out
    (`ManagedBrowser.user_tab_on`). A page not opened, so trying again later works and nothing counts as broken."""


EMPTY_NOTE = ("the page shows nothing yet, after waiting 10 seconds: it is still loading or drawing itself, not unreadable. "
              "Wait a few seconds and snapshot again, take a screenshot to see it, or open it anew; don't conclude it "
              "can't be read until a screenshot shows it blank too")

COMMANDS = {"open", "snapshot", "text", "click", "hover", "type", "select", "press", "scroll", "upload", "screenshot", "tabs",
            "tab", "back", "front", "sign-in", "profile", "report", "signed-out", "extract", "route", "sync", "recipe", "push"}


def steps_of(command: str) -> list[dict]:
    """The scripts/browser.py actions in a shell command, as the steps the chat shows ("Click “Add position”").

    Claude often runs several in one go: `B='python …/browser.py --data …'; $B open …; for s in a b; do
    $B open …/$s; done; $B text | grep …`. Every browser call in it becomes a step, in order:
    {"cmd": "click", "ref": "12"}, {"cmd": "type", "ref": "13", "text": "..."}, {"cmd": "open", "url": ...};
    steps inside a loop carry "loop": True. Other commands give []."""
    if "browser.py" not in command:
        return []
    lines = command.split("\n")
    script, bodies = [], {}
    i = 0
    while i < len(lines):   # heredocs: their text is what goes in (type --stdin, profile --stdin)
        line = lines[i]
        m = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", line)
        if m:
            end = next((j for j in range(i + 1, len(lines)) if lines[j].strip() == m.group(1)), len(lines))
            key = f"__heredoc{len(bodies)}__"
            bodies[key] = "\n".join(lines[i + 1:end])
            script.append(line[:m.start()] + " " + key + " " + line[m.end():])
            i = end + 1
            continue
        script.append(line)
        i += 1
    text = "\n".join(script)
    names = {m.group(1) for m in re.finditer(r"\b(\w+)=(['\"])([^'\"]*browser\.py[^'\"]*)\2", text)}
    steps: list[dict] = []
    loop = 0
    for seg in _segments(text):
        words = seg.split(None, 1)
        if not words:
            continue
        head = words[0]
        if head in ("do", "then", "else", "{", "("):
            if head == "do":
                loop += 1
            seg = words[1] if len(words) > 1 else ""
            words = seg.split(None, 1)
            if not words:
                continue
            head = words[0]
        if head == "done":
            loop = max(0, loop - 1)
            continue
        if "browser.py" in seg and not re.match(r"\w+=", seg):
            rest = seg[seg.index("browser.py") + len("browser.py"):].lstrip("\"'")
        elif head.strip('"').lstrip("$").strip("{}") in names and head.strip('"').startswith("$"):
            rest = words[1] if len(words) > 1 else ""
        else:
            continue
        body = next((bodies[k] for k in bodies if k in rest), "")
        for k in bodies:
            rest = rest.replace(k, "")
        step = _step(rest, body)
        if step:
            if loop:
                step["loop"] = True
            steps.append(step)
    return steps


def _segments(text: str) -> list[str]:
    """Split a shell line at ; && || | and new lines, outside quotes; what follows a pipe is dropped
    (grep, sed, head: they filter what the browser printed)."""
    out, cur, quote, i, piped = [], [], "", 0, False
    while i < len(text):
        c = text[i]
        if quote:
            cur.append(c)
            if c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
            cur.append(c)
        elif c in ";\n" or text.startswith("&&", i) or text.startswith("||", i) or c == "|":
            if not piped:
                out.append("".join(cur).strip())
            cur = []
            piped = c == "|" and not text.startswith("||", i)
            i += 2 if text.startswith(("&&", "||"), i) else 1
            continue
        else:
            cur.append(c)
        i += 1
    if not piped:
        out.append("".join(cur).strip())
    return [x for x in out if x]


def _step(rest: str, body: str) -> dict | None:
    try:
        words = shlex.split(rest, posix=True)
    except ValueError:
        words = rest.split()
    args, flags, i = [], {}, 0
    while i < len(words):
        w = words[i]
        if w.startswith("--"):
            name = w[2:]
            if name in ("data", "text", "file", "note", "in", "max", "down") and i + 1 < len(words):
                flags[name] = words[i + 1]
                i += 2
                continue
            flags[name] = True
        elif not w.startswith((">", "2>", "&", "<")):
            args.append(w)
        i += 1
    if not args:
        return None
    cmd, a = args[0], [x.strip("\"'") for x in args[1:]]
    if cmd not in COMMANDS:   # a cut-off command line (older chats kept only its start)
        return None
    step: dict[str, Any] = {"cmd": cmd}
    if cmd in ("open", "sign-in") and a:
        step["url"] = a[0]
    elif cmd == "snapshot":
        step["part"] = "dialog" if flags.get("dialog") else ("part" if flags.get("in") else "page")
    elif cmd in ("click", "hover", "type", "select", "upload", "scroll") and a:
        step["ref"] = a[0]
    if cmd == "type":
        step["text"] = str(flags.get("text") if isinstance(flags.get("text"), str) else body)[:300]
    elif cmd == "select" and len(a) > 1:
        step["option"] = a[1]
    elif cmd == "press" and a:
        step["key"] = a[0]
    elif cmd == "upload":
        step["files"] = [Path(f).name for f in a[1:]]
    elif cmd == "tab" and a:
        step["index"] = a[0]
    elif cmd in ("profile", "signed-out", "route", "sync") and a:
        step["site"] = a[0]
    elif cmd in ("recipe", "push") and len(a) >= 2:
        step.update(site=a[0], id=a[1], dry=bool(flags.get("dry")))
    elif cmd == "report" and len(a) >= 3:
        step.update(site=a[0], id=a[1], state=a[2], note=str(flags.get("note") or "")[:200])
    return step


def find_browser(prefer: str | None = None) -> tuple[str, str] | None:
    """(name, path) of Chrome, else Edge. `prefer`: a path, or "chrome" / "msedge"."""
    if prefer and Path(prefer).is_file():
        return ("msedge" if "edge" in Path(prefer).name.lower() else "chrome", prefer)
    env = os.environ
    cands = {
        "chrome": [Path(env.get(v, "")) / "Google/Chrome/Application/chrome.exe"
                   for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if env.get(v)],
        "msedge": [Path(env.get(v, "")) / "Microsoft/Edge/Application/msedge.exe"
                   for v in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA") if env.get(v)],
    }
    for name, exe in (("chrome", "google-chrome"), ("chrome", "chromium"), ("msedge", "microsoft-edge")):
        found = shutil.which(exe)
        if found:
            cands[name].append(Path(found))
    order = [prefer] if prefer in cands else []
    for name in order + [n for n in ("chrome", "msedge") if n not in order]:
        for p in cands[name]:
            if p.is_file():
                return name, str(p)
    return None


NAMES = {"chrome": "Google Chrome", "msedge": "Microsoft Edge"}

from .handoff import Handoff, NetLog  # noqa: E402  (after BrowserError and UserHasControl, which it raises)


def _host(url: str) -> str:
    """The site a page is on, for the bar ("leapmotor.zhiye.com")."""
    m = re.match(r"https?://(?:www\.)?([^/:?#]+)", url or "")
    return m.group(1) if m else url


def _said(target: str) -> str:
    """A control as the bar names it: its visible name in the language's quotes (snapshot.js `target` gives
    `button "Sign in"`), else what kind of control it is."""
    m = re.search(r'"(.*)"', target or "")
    name = (m.group(1) if m else "").strip()
    if not name:
        return t("an element")
    from .i18n import current
    name = name if len(name) <= 40 else name[:39] + "…"
    # the quotes of the interface's language, as its catalog writes them (「登录」 in Chinese and Japanese)
    return f"「{name}」" if current() in ("zh", "ja") else f"“{name}”"

# A browser nobody sees. Edge hands each tab to Windows 11's Alt+Tab (WindowTabManager, "show tabs from apps")
# even with no window on screen, and Windows keeps those entries after the browser has gone: every test run
# left "Resume Studio" tiles in Alt+Tab that could not be clicked (2026-11-14). Edge's own log shows the feature
# turned off registers no tab; Chrome ignores the name. Of repeated --disable-features switches only the last
# counts: nothing else here passes one, and the tests' Playwright launches merge it into Playwright's own list
# (tests/conftest.py EDGE_ARGS).
NO_ALT_TAB_FEATURE = "msWindowTabManagerPublic"
NO_ALT_TAB = "--disable-features=" + NO_ALT_TAB_FEATURE
HEADLESS_ARGS = ["--headless=new", "--window-size=1280,900", NO_ALT_TAB]
# Session cookies (no expiry: 北森's italent-sessionid, many sites' JSESSIONID) end when the browser closes, and
# this browser closes often (a minute after its work, and to open again with a window). Resume Studio keeps them
# across that, as Chrome does for "continue where you left off": read at every close, set again at the next start,
# kept with DPAPI (core/dpapi.py) like Chrome's own cookies, never in the clear.
SESSION_JAR = "Resume Studio session cookies"
JAR_DAYS = 30
COOKIE_KEYS = ("name", "value", "domain", "path", "secure", "httpOnly", "sameSite", "priority", "sourceScheme",
               "sourcePort", "partitionKey")


def profile_holder(profile: Path) -> int | None:
    """The process id of the browser that has this profile open, if one does. Chromium finds its own
    running instance the same way: on Windows by a hidden window named after the profile folder, elsewhere
    by the `SingletonLock` link ("host-pid")."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        hwnd = user32.FindWindowW("Chrome_MessageWindow", str(profile))
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value or None
    try:
        pid = int(os.readlink(profile / "SingletonLock").rsplit("-", 1)[1])
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError, IndexError):
        return None

def front_window_of(pid: int) -> bool:
    """Restore (when minimised) and bring forward the top browser window process `pid` owns. Called on the user's
    own click in Resume Studio's window, whose process holds the foreground, so Windows lets it hand the focus on.
    False when it has no window on screen, or elsewhere than Windows."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value.startswith("Chrome_WidgetWin"):
                found.append(hwnd)
                return False   # the top one: EnumWindows goes from the front of the Z order
        return True

    user32.EnumWindows(each, 0)
    if not found:
        return False
    hwnd = found[0]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)   # SW_RESTORE
    return bool(user32.SetForegroundWindow(hwnd))


# key name -> (key, code, Windows virtual key code, text)
KEYS = {
    "Enter": ("Enter", "Enter", 13, "\r"), "Tab": ("Tab", "Tab", 9, ""), "Escape": ("Escape", "Escape", 27, ""),
    "Backspace": ("Backspace", "Backspace", 8, ""), "Delete": ("Delete", "Delete", 46, ""),
    "ArrowDown": ("ArrowDown", "ArrowDown", 40, ""), "ArrowUp": ("ArrowUp", "ArrowUp", 38, ""),
    "ArrowLeft": ("ArrowLeft", "ArrowLeft", 37, ""), "ArrowRight": ("ArrowRight", "ArrowRight", 39, ""),
    "Home": ("Home", "Home", 36, ""), "End": ("End", "End", 35, ""), "PageDown": ("PageDown", "PageDown", 34, ""),
    "PageUp": ("PageUp", "PageUp", 33, ""), "Space": (" ", "Space", 32, " "),
}
MODIFIERS = {"alt": 1, "ctrl": 2, "control": 2, "meta": 4, "cmd": 4, "shift": 8}


class ManagedBrowser:
    def __init__(self, profile_root: Path, log: Path, *, prefer: str | None = None, headless: bool = False,
                 pace: float = 1.0, idle_close: float = 60.0):
        self.profile_root = Path(profile_root).resolve()   # the browser ignores a relative --user-data-dir
        self.log = Path(log)
        self.prefer = prefer or os.environ.get("RESUME_STUDIO_BROWSER") or None
        self.headless = headless
        self.pace = pace                      # 0 in tests: no human-like pauses
        self.conn: Connection | None = None
        self.proc: subprocess.Popen | None = None
        self.kind = ""
        self.state = "off"                    # off | starting | running | error | signin
        self.error = ""
        self.signin_url = ""                  # sign-in mode: the page it opened at
        # what the plain window is for: "signin" (the user signs in, then switches back to the controlled browser at
        # that page) or "browse" (a site that refuses a controlled browser, opened for the user to look around in;
        # closed when work needs the browser, and never opened again at that page under control)
        self.signin_purpose = "signin"
        self.returning = False                # switching back from sign-in mode (end_sign_in) right now
        # `lock` guards the bookkeeping only (the tabs, which work has which, starting and stopping): held for
        # moments. What a piece of work does on its page holds that work's own lock (`_page`), so two chats, a
        # scan and a check read their pages at the same time instead of queuing behind the slowest (2026-11-04:
        # the daily scan held one lock for minutes and every chat's command waited, then timed out)
        self.lock = threading.RLock()
        self.work_locks: dict[str | None, threading.RLock] = {}
        self.pages: dict[str, dict] = {}      # targetId -> {url, title, opener}
        # Each piece of work drives a tab of its own, so two of them never land on each other's page: a chat by
        # its id (scripts/browser.py sends it), a check for updates by its site, read_page by its tab. None is
        # the window's own (showing a site to the user). `current` is the tab of the work this thread does.
        self.tab_of: dict[str | None, str] = {}
        self.local = threading.local()
        self.acting_now: dict[str, int] = {}  # work inside `acting()` right now
        self.active: Callable[[str], bool] | None = None   # work that may send its next command any moment (a chat replying)
        self.last_tab: str | None = None      # the tab last worked in: what the window shows
        self.closed: set[str] = set()         # tabs closed here: a late event about one never brings it back
        self.sessions: dict[str, str] = {}    # targetId -> sessionId
        self.contexts: dict[str, int] = {}    # sessionId -> isolated world's execution context
        self.on_change: Callable[[], None] | None = None
        # who the browser is for: "work" when a scan, a check or Claude started it (it closes itself once that is
        # done), "user" when the user opened it or was shown it (it stays until they close it)
        self.owner = ""
        self.holds = 0                        # work using it now (a scan's route, a check for updates)
        self.busy: Callable[[], bool] | None = None   # other work that may use it at any moment (a chat replying)
        self.last_used = 0.0
        self.idle_close = idle_close          # seconds after the work is done
        self.closing = False                  # within CLOSE_WARNING of closing itself
        # Reading needs no window: a scan, a lookup or a chat reading pages runs the browser with none (headless),
        # so nothing shows up beside the screen's edge or flashes in the taskbar while the user is in another app
        # (2026-11-09). It gets a window only when the user should see it: they ask to, they sign in, or work is
        # done there on their behalf (`show`). `shown` says which this one is.
        self.shown = False
        self.ua: dict | None = None           # a windowless browser's user agent, said as a windowed one says it
        # who drives each tab, the AI or the user, and the bar on the page that shows it (core/handoff.py)
        self.handoff = Handoff(self)
        self.netlogs: dict[str, NetLog] = {}  # sessionId -> what its page asked the network for lately
        self.joined: dict[str, tuple[str, str]] = {}   # work in the user's own tab on a site: (tab, the page they were on)

    # ---- whose tab ------------------------------------------------------------
    @property
    def work(self) -> str | None:
        """The piece of work this thread is doing (None: the window's own)."""
        return getattr(self.local, "work", None)

    @property
    def current(self) -> str | None:
        return self.tab_of.get(self.work)

    @current.setter
    def current(self, tid: str | None) -> None:
        if tid is None:
            self.tab_of.pop(self.work, None)
        else:
            self.tab_of[self.work] = tid

    class _Acting:
        def __init__(self, b: "ManagedBrowser", key: str | None):
            self.b, self.key = b, key

        def __enter__(self):
            self.before = self.b.work
            self.b.local.work = self.key
            if self.key is not None:
                with self.b.working_flip():
                    self.b.acting_now[self.key] = self.b.acting_now.get(self.key, 0) + 1
            return self.b

        def __exit__(self, *exc):
            self.b.local.work = self.before
            if self.key is not None:
                with self.b.working_flip():
                    n = self.b.acting_now.get(self.key, 1) - 1
                    if n:
                        self.b.acting_now[self.key] = n
                    else:
                        self.b.acting_now.pop(self.key, None)
            return False

    def acting(self, key: str | None) -> "ManagedBrowser._Acting":
        """`with browser.acting(chat_id):` around what one piece of work does: it works in that work's own tab."""
        return self._Acting(self, key or None)

    def _page(self) -> "ManagedBrowser._Waited":
        """The lock of the work this thread does: its commands run one at a time, other work's alongside. Refused
        (UserHasControl) while the work's tab is the user's: they took it over, or they are signing in."""
        key = self.work
        self.handoff.gate(self.tab_of.get(key), key)
        with self.lock:
            lk = self.work_locks.get(key)
            if lk is None:
                lk = self.work_locks[key] = threading.RLock()
        return self._Waited(self, lk, "an earlier command of this same work")

    class _Waited:
        """Takes a lock, and when that had to wait, keeps how long and for what (`waited` on the thread), so the
        answer can say so: time spent behind other work is never the page's slowness."""
        def __init__(self, b: "ManagedBrowser", lk: Any, what: str):
            self.b, self.lk, self.what = b, lk, what

        def __enter__(self):
            if not self.lk.acquire(blocking=False):
                t0 = time.time()
                self.lk.acquire()
                w = getattr(self.b.local, "waited", None) or {}
                w[self.what] = w.get(self.what, 0.0) + time.time() - t0
                self.b.local.waited = w
            return self.b

        def __exit__(self, *exc):
            self.lk.release()
            return False

    def take_waited(self) -> dict[str, float]:
        """What this thread's commands waited for, since it was last asked (seconds by what)."""
        w = getattr(self.local, "waited", None) or {}
        self.local.waited = {}
        return w

    def _shared(self) -> "ManagedBrowser._Waited":
        """The bookkeeping lock: held for moments, except while the browser starts or stops."""
        return self._Waited(self, self.lock, "the browser starting, or other work choosing its tab")

    def _busy_with(self, key: str | None) -> bool:
        if key is None:
            return False          # the window's own: a page shown to the user is never in the way
        if self.acting_now.get(key):
            return True
        try:
            return bool(self.active and self.active(key))
        except Exception:  # noqa: BLE001
            return False

    def _taken(self, tid: str, key: str | None) -> bool:
        """Another piece of work is using tab `tid` now."""
        return any(t == tid and k != key and self._busy_with(k) for k, t in list(self.tab_of.items()))

    # ---- lifecycle -----------------------------------------------------------
    def profile_dir(self, kind: str) -> Path:
        return self.profile_root / kind

    def status(self) -> dict:
        found = find_browser(self.prefer)
        shown = self.last_tab if self.last_tab in self.pages else self.tab_of.get(None)
        page = self.pages.get(shown or "") or {}
        if self.state == "running" and (self.conn is None or self.conn.closed):
            self._lost()
        return {"state": self.state, "error": self.error, "browser": NAMES.get(self.kind or (found or ("", ""))[0], ""),
                "found": bool(found), "url": page.get("url", ""), "title": page.get("title", ""),
                "tabs": sum(1 for p in self.pages.values() if p.get("type") == "page"), "signin_url": self.signin_url,
                "signin_purpose": self.signin_purpose if self.state == "signin" else "",
                "owner": self.owner, "closing": self.closing, "shown": self.shown, "working": self.working,
                "seq": getattr(self, "seq", 0)}

    @property
    def working(self) -> bool:
        """Work is using the browser this moment (a scan's read, a chat's command): the window shows it busy."""
        return bool(self.holds or self.acting_now)

    @contextlib.contextmanager
    def working_flip(self):
        """The bookkeeping lock around a change to `holds` / `acting_now`; the window hears when `working` flips."""
        with self.lock:
            was = self.working
            yield
            now = self.working
        if was != now:
            self._changed()

    def _changed(self) -> None:
        # every change is numbered (status()["seq"]): an answer built before it never draws over it in the window
        self.seq = getattr(self, "seq", 0) + 1
        if self.on_change:
            try:
                self.on_change()
            except Exception:  # noqa: BLE001
                pass

    def _lost(self) -> None:
        self.state, self.conn, self.owner, self.closing, self.shown, self.ua = "off", None, "", False, False, None
        self.pages, self.sessions, self.contexts, self.tab_of, self.last_tab = {}, {}, {}, {}, None
        self.closed = set()
        self.netlogs = {}
        self.handoff.reset()

    def ensure(self, window: bool = False) -> bool:
        """Running and connected, starting it (or reattaching to the one left open) when needed: without a window,
        unless `window` (then a windowless one running now is opened anew with one, see `show`).
        True when this call started the browser (a caller that did may close it again when it is done)."""
        with self.lock:
            if self.conn is not None and not self.conn.closed:
                if window and not self.shown:
                    self._reopen_shown()
                    return False
                return False
            if getattr(self.local, "look_only", False):   # a watcher's look (autofill's sign-in watch): never a start
                raise BrowserError("The browser isn't running.")
            if self.state == "signin" and self.signin_purpose == "browse":
                raise BrowserError("The user is looking around a site in a plain browser window, without Resume "
                                   "Studio's control (the site refuses a controlled browser). Resume Studio's browser "
                                   "opens again once they close that window, or choose \"Close window\" in Resume Studio.")
            if self.state == "signin":
                raise BrowserError("The browser is open for signing in, without Resume Studio's control. "
                                   "When the sign-in is done, switch back in the window (or close that browser window).")
            self._lost()
            found = find_browser(self.prefer)
            if not found:
                self.state, self.error = "error", "no-browser"
                self._changed()
                raise BrowserError("Neither Google Chrome nor Microsoft Edge was found on this computer.")
            self.kind, exe = found
            profile = self.profile_dir(self.kind)
            port_file = profile / "DevToolsActivePort"
            self.state, self.error = "starting", ""
            self._changed()
            started = False
            try:
                port = self._live_port(port_file)
                if port is None:
                    port_file.unlink(missing_ok=True)
                    # the one just closed may still be letting go of the profile (a busy machine, 2026-11-10): a new
                    # one would hand its address to it and exit, and the start failed
                    self._wait_free(profile, timeout=15)
                    self._launch(exe, profile, window)
                    started = True
                    try:
                        port = self._wait_port(port_file)
                    except ClosedAtStart:
                        # it handed over to the one still closing and went with it (CI, 2026-12-29): that one is gone now
                        self._wait_free(profile, timeout=15)
                        self._launch(exe, profile, window)
                        port = self._wait_port(port_file)
                    self.shown = window
                else:   # one left open by an earlier run: shown unless it is a windowless one
                    # (Edge names itself "Edg/…" either way; the user agent says HeadlessChrome)
                    self.shown = "HeadlessChrome" not in str(version_info(port).get("User-Agent", ""))
                self._connect(port)
                if started:
                    self._restore_session_cookies()
            except (BrowserError, CdpError, OSError) as e:
                self.state, self.error = "error", str(e)
                self._changed()
                raise BrowserError(str(e)) from e
            self.state = "running"
            # one left open by an earlier run of the app was not started for this work: it is the user's, unless it
            # has no window (nobody can be using it: it closes itself like one work started)
            work = started or not self.shown
            self.owner, self.last_used = ("work" if work else "user"), time.time()
            if work:
                threading.Thread(target=self._close_when_done, args=(self.conn,), daemon=True, name="browser-idle").start()
            self._changed()
            if window and not self.shown:
                self._reopen_shown()
            return started

    def _reopen_shown(self) -> None:
        """The windowless browser, opened anew with a window on the same profile (one profile is one browser
        process, so it can't just grow a window). Each piece of work finds its page again, in a tab of its own as
        before; what was typed into a page and not sent is lost, so work that fills a form shows the browser first."""
        with self.lock:
            keep = [(k, (self.pages.get(t) or {}).get("url", "")) for k, t in self.tab_of.items()
                    if not str(k or "").startswith("read:")]
            last = next((k for k, t in self.tab_of.items() if t == self.last_tab), None)
            owner = self.owner
            self.stop()
            if not self._wait_free(self.profile_dir(self.kind)):
                raise BrowserError(f"{NAMES.get(self.kind, 'The browser')} didn't close to open again with a window. Try again.")
            self.ensure(window=True)
            assert self.conn is not None
            if owner == "user":
                self.owner = "user"
            for k, url in keep:
                if not url.startswith(("http://", "https://")):
                    continue
                tid = self.tab_of.get(None) if k is None else self._new_tab()
                if tid is None:
                    tid = self.tab_of[None] = self._new_tab()
                self.tab_of[k] = tid
                try:
                    sid = self.conn.send("Target.attachToTarget", {"targetId": tid, "flatten": True})["sessionId"]
                    self.sessions[tid] = sid
                    self.conn.send("Page.enable", session=sid)
                    self.conn.send("Page.navigate", {"url": url}, session=sid)
                except CdpError:
                    pass   # the work's next command opens it again
                if k == last:
                    self.last_tab = tid
            self._changed()

    def _live_port(self, port_file: Path) -> int | None:
        try:
            port = int(port_file.read_text(encoding="utf-8").split()[0])
            version_info(port, timeout=1.0)
            return port
        # the port of a browser long gone, taken since by something that isn't one (it answered with a garbled line,
        # http.client.BadStatusLine, and the browser didn't start: CI, 2026-12-02)
        except (OSError, ValueError, IndexError, http.client.HTTPException):
            return None

    def _launch(self, exe: str, profile: Path, window: bool = False) -> None:
        profile.mkdir(parents=True, exist_ok=True)
        self.log.parent.mkdir(parents=True, exist_ok=True)
        args = [exe, f"--user-data-dir={profile}", "--remote-debugging-port=0", "--no-first-run",
                "--no-default-browser-check", "--disable-search-engine-choice-screen",
                # the user watches Resume Studio, so this window is often behind it: keep it rendering
                # (otherwise screenshots stall and pages pause their timers)
                "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                "--disable-background-timer-throttling"]
        if self.headless or not window:   # self.headless: the tests', never with a window
            args += HEADLESS_ARGS
        args.append("about:blank")
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        with open(self.log, "ab") as logf:
            self.proc = subprocess.Popen(args, stdout=logf, stderr=logf, stdin=subprocess.DEVNULL, creationflags=flags)

    def _wait_port(self, port_file: Path, timeout: float = 120.0) -> int:
        """The port of the browser just started. A first start on a fresh profile, on a busy machine, is slow: on
        GitHub's runner beside other tests' browsers it took more than 25 s (CI, 2026-12-03), so the wait goes on
        while the browser is still starting, up to `timeout` (Playwright allows a launch 180 s). One that closed
        fails within 10 s, as before."""
        end = time.time() + timeout
        gone = 0.0
        while time.time() < end:
            port = self._live_port(port_file)
            if port is not None:
                return port
            # the process we started may hand over to another and exit (Edge's startup boost does): the browser
            # then comes up a moment later, so only a port that never appears after that is a failure
            if self.proc and self.proc.poll() is not None and not port_file.exists():
                gone = gone or time.time()
                if time.time() - gone > 10:
                    raise ClosedAtStart(f"{NAMES.get(self.kind, 'The browser')} closed right after starting (see {self.log}).")
            time.sleep(0.2)
        raise BrowserError(f"{NAMES.get(self.kind, 'The browser')} didn't open its debugging port in time (see {self.log}).")

    def _connect(self, port: int) -> None:
        info = version_info(port)
        self.ua = self._windowed_ua(str(info.get("User-Agent") or ""))
        conn = Connection(info["webSocketDebuggerUrl"])
        conn.listeners.append(self._on_event)
        self.conn = conn
        conn.send("Target.setDiscoverTargets", {"discover": True})
        for t in conn.send("Target.getTargets").get("targetInfos", []):
            self._track(t)
        pages = [tid for tid, p in self.pages.items() if p["type"] == "page"]
        self.tab_of = {None: pages[-1] if pages else self._new_tab()}
        self.handoff.start()

    def _windowed_ua(self, ua: str) -> dict | None:
        """A windowless browser names itself "HeadlessChrome" in its user agent, which some sites refuse; every
        page it works on is told the user agent the same browser says with a window (a real browser either way).
        None for a browser with a window."""
        if "HeadlessChrome" not in ua:
            return None
        full = (re.search(r"HeadlessChrome/([\d.]+)", ua) or re.search(r"Chrome/([\d.]+)", ua) or [None, "0"])[1]
        major = full.split(".")[0]
        brand = "Microsoft Edge" if self.kind == "msedge" else "Google Chrome"
        brands = [{"brand": "Chromium", "version": major}, {"brand": brand, "version": major},
                  {"brand": "Not?A_Brand", "version": "99"}]
        meta = {"brands": brands, "fullVersionList": [{**b, "version": full if b["brand"] != "Not?A_Brand" else "99.0.0.0"}
                                                      for b in brands],
                "fullVersion": full, "platform": "Windows" if os.name == "nt" else "Linux", "platformVersion": "",
                "architecture": "x86", "model": "", "mobile": False, "bitness": "64", "wow64": False}
        return {"userAgent": ua.replace("HeadlessChrome", "Chrome"), "userAgentMetadata": meta}

    def _new_tab(self, **opts: Any) -> str:
        """A blank tab, known at once (its targetCreated event may come after the first command for it)."""
        assert self.conn is not None
        tid = self.conn.send("Target.createTarget", {"url": "about:blank", **opts})["targetId"]
        self.pages.setdefault(tid, {"type": "page", "url": "about:blank", "title": "", "opener": None})
        return tid

    def _in_front(self, tid: str) -> bool:
        """The tab is the one the window shows. A tab never driven (no session) counts as in front: it is the
        user's, so nothing is assumed."""
        sid = self.sessions.get(tid)
        if sid is None or self.conn is None:
            return True
        try:
            r = self.conn.send("Runtime.evaluate", {"expression": "document.visibilityState", "returnByValue": True},
                               session=sid, timeout=3.0)
            return (r.get("result") or {}).get("value") != "hidden"
        except Exception:  # noqa: BLE001 - can't tell: leave it alone
            return True

    def _track(self, t: dict) -> None:
        if t.get("type") != "page" or t.get("targetId") in self.closed:
            return
        self.pages[t["targetId"]] = {"type": "page", "url": t.get("url", ""), "title": t.get("title", ""),
                                     "opener": t.get("openerId")}

    def _on_event(self, msg: dict) -> None:
        method, p = msg.get("method"), msg.get("params") or {}
        if method in ("Target.targetCreated", "Target.targetInfoChanged"):
            info = p.get("targetInfo") or {}
            known = info.get("targetId") in self.pages
            self._track(info)
            # a page opened from one being worked on (a link with target=_blank): that work follows it
            if method == "Target.targetCreated" and not known and info.get("type") == "page" and info.get("openerId"):
                for k, t in list(self.tab_of.items()):
                    if t == info["openerId"]:
                        self.tab_of[k] = info["targetId"]
            self._changed()
        elif method == "Target.targetDestroyed":
            tid = p.get("targetId")
            self.pages.pop(tid, None)
            self.handoff.forget(tid)
            sid = self.sessions.pop(tid, None)
            if sid:
                self.contexts.pop(sid, None)
                self.netlogs.pop(sid, None)
            for k, t in list(self.tab_of.items()):
                if t == tid:
                    self.tab_of.pop(k, None)   # its next command finds it another tab
            self._changed()
        elif method == "Runtime.executionContextsCleared" or method == "Page.frameNavigated":
            sid = msg.get("sessionId")
            if sid and (method != "Page.frameNavigated" or not (p.get("frame") or {}).get("parentId")):
                self.contexts.pop(sid, None)
                self.handoff.page_changed(sid)
        elif method in ("Network.requestWillBeSent", "Network.responseReceived"):
            log = self.netlogs.get(msg.get("sessionId") or "")
            if log is not None:
                log.event(method, p)

    # ---- sign-in mode ---------------------------------------------------------
    # Some sites refuse to sign in a browser that is being driven: their risk checks see
    # `navigator.webdriver`, which the debugging port turns on, and quietly drop the request (Xinghe's
    # "send the code" did). Sign-in mode closes Resume Studio's browser and opens the same profile
    # as a plain browser, with no debugging port, so the user signs in like anywhere else. The
    # sign-in stays in the profile; switching back closes that window normally (so it saves its
    # cookies) and the next command opens the controlled browser again.
    def sign_in(self, url: str, purpose: str = "signin") -> dict:
        """`purpose` "browse": the same plain window, for a site that refuses a controlled browser (see
        `signin_purpose`). Opening one while a plain window is up hands the address to it (a new tab there)."""
        if not url.startswith(("http://", "https://")):
            raise BrowserError("only http(s) addresses can be opened")
        with self.lock:
            # looking around never cuts off a scan's read or a chat's command on the controlled browser (a sign-in
            # may: the user's "No code arriving?" comes while the AI waits for that very sign-in)
            if purpose == "browse" and self.working:
                raise BrowserError("Resume Studio is using its browser right now. Try again when that work is done.")
            if self.state == "signin" and purpose == "browse" == self.signin_purpose and self.kind and not self.headless \
                    and profile_holder(self.profile_dir(self.kind)):
                found = find_browser(self.prefer)
                if found and found[0] == self.kind:
                    # the running browser on this profile takes the address and opens it in its window
                    subprocess.Popen([found[1], f"--user-data-dir={self.profile_dir(self.kind)}", url],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                     creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
                    self.signin_url = url
                    self._changed()
                    return self.status()
            if self.state == "signin":
                self._close_signin()
            self.stop()
            found = find_browser(self.prefer)
            if not found:
                self.state, self.error = "error", "no-browser"
                self._changed()
                raise BrowserError("Neither Google Chrome nor Microsoft Edge was found on this computer.")
            self.kind, exe = found
            profile = self.profile_dir(self.kind)
            port = self._live_port(profile / "DevToolsActivePort")   # one left open by an earlier window
            if port is not None:
                try:
                    self._connect(port)
                except (CdpError, OSError):
                    pass
                self.stop()
            if not self._wait_free(profile):
                raise BrowserError(f"{NAMES.get(self.kind, 'The browser')} is still open on Resume Studio's profile. Close it, then try again.")
            profile.mkdir(parents=True, exist_ok=True)
            self.log.parent.mkdir(parents=True, exist_ok=True)
            args = [exe, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                    "--disable-search-engine-choice-screen"]
            if self.headless:
                args += HEADLESS_ARGS
            args.append(url)
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            with open(self.log, "ab") as logf:
                proc = subprocess.Popen(args, stdout=logf, stderr=logf, stdin=subprocess.DEVNULL, creationflags=flags)
            self.proc, self.state, self.error, self.signin_url = proc, "signin", "", url
            self.signin_purpose = purpose if purpose in ("signin", "browse") else "signin"
            threading.Thread(target=self._watch_signin, args=(proc,), daemon=True).start()
            self._changed()
            return self.status()

    def _watch_signin(self, proc: subprocess.Popen) -> None:
        """The user closed the sign-in window themselves: the browser is simply off. The process started may
        have handed over to another and exited (Edge's startup boost), so what counts is the profile's holder,
        once it has shown up (or the process started has gone and none came within a few seconds)."""
        profile = self.profile_dir(self.kind)
        started, seen = time.time(), False
        while self.proc is proc and self.state == "signin":
            if profile_holder(profile):
                seen = True
            elif seen or (proc.poll() is not None and time.time() - started > 10):
                break
            time.sleep(0.5)
        with self.lock:
            if self.proc is proc and self.state == "signin":
                self.proc, self.state, self.signin_url = None, "off", ""
                self._changed()

    def end_sign_in(self) -> dict:
        """Close the sign-in window and bring the controlled browser back at the page signed in to. `returning`
        is on all the while: the browser is off for a moment in between, which is not the user closing it."""
        self.returning = True
        try:
            with self.lock:
                # a site looked around in a plain window refuses the controlled browser: that page isn't opened again
                url = self.signin_url if self.signin_purpose != "browse" else ""
                if self.state == "signin":
                    self._close_signin()
            if url:
                try:
                    self.ensure(window=True)   # the user is looking at that page: it opens where they can see it
                    self.open(url)
                    self.front()
                except CdpError as e:   # the browser just started and a page didn't answer yet: say so, never a 500
                    raise BrowserError(f"The browser is back, but {url} didn't open yet ({e}). Open it again.") from e
            return self.status()
        finally:
            self.returning = False

    def adopt_window_tab(self) -> None:
        """The work this thread does takes the window's own tab: after the user signed in without remote control and
        switched back, the page they signed in on opens there (end_sign_in), and it is the page this work asked them
        to sign in on. Any other time a chat never takes that tab (see _session_locked)."""
        with self.lock:
            tid = self.tab_of.get(None)
            if self.work is not None and tid in self.pages:
                self.current = tid

    def leave_browse(self) -> bool:
        """The user asked, from the window, for work on the browser (check for updates, push changes, show it): a
        plain window opened only to look around closes first (a normal close, so its cookies are kept). A sign-in
        window stays: the user may be halfway through a code. True when one was closed."""
        with self.lock:
            if self.state != "signin" or self.signin_purpose != "browse":
                return False
            self.returning = True
            try:
                self._close_signin()
            finally:
                self.returning = False
            return True

    def front_plain(self) -> bool:
        """Bring the plain window (sign-in mode, or a site looked around in) to the front: the user chose it on the
        browser chip. True when a window of it came forward. It has no debugging port, so this goes by the window
        the profile's browser process owns."""
        with self.lock:
            if self.state != "signin" or not self.kind:
                return False
            pid = profile_holder(self.profile_dir(self.kind))
        return bool(pid) and front_window_of(pid)

    def _close_signin(self) -> None:
        profile = self.profile_dir(self.kind)
        pid = profile_holder(profile) or (self.proc.pid if self.proc is not None and self.proc.poll() is None else None)
        if pid:
            # a normal close (WM_CLOSE on Windows, SIGTERM elsewhere), so the browser writes its cookies;
            # a forced kill could lose the sign-in that just happened
            if self.headless:   # the tests' browser has no window to close
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    os.kill(pid, 9)
            elif os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True,   # not /T: its children refuse it
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.kill(pid, 15)
        if not self._wait_free(profile, timeout=15):
            raise BrowserError("The sign-in window didn't close. Close it yourself, then switch back.")
        self.proc, self.state, self.signin_url = None, "off", ""
        self._changed()

    @staticmethod
    def _wait_free(profile: Path, timeout: float = 10.0) -> bool:
        """Wait for the last browser on this profile to let go of it (a second one would just hand the
        address to the first and exit). False: one still has it open."""
        end = time.time() + timeout
        while profile_holder(profile):
            if time.time() >= end:
                return False
            time.sleep(0.2)
        return True

    def stop(self) -> None:
        """Close the browser (its profile, with the sign-ins, stays), and the windowless one reading beside it."""
        bg = getattr(self, "_bg", None)
        if bg is not None and bg.state == "running":
            with contextlib.suppress(Exception):
                bg.stop()
        with self.lock:
            if self.state == "signin":
                self._close_signin()
                return
            if self.conn is not None and not self.conn.closed:
                self.keep_session_cookies()
                try:
                    self.conn.send("Browser.close", timeout=5)
                except CdpError:
                    pass
                self.conn.close()
            if self.proc is not None:
                try:
                    self.proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                self.proc = None
            self._lost()
            self._changed()

    # ---- session cookies, kept across a restart ------------------------------------
    def _jar(self) -> Path:
        return self.profile_dir(self.kind) / SESSION_JAR

    def keep_session_cookies(self) -> int:
        """Keep the browser's session cookies for its next start (at every close, and after a sign-in, so a window
        the user closes themselves loses little). How many were kept; 0 when it couldn't ask."""
        conn = self.conn
        if conn is None or conn.closed or not self.kind:
            return 0
        try:
            cookies = conn.send("Storage.getCookies", {}, timeout=3).get("cookies") or []
        except CdpError:
            return 0
        keep = [{k: c[k] for k in COOKIE_KEYS if k in c} for c in cookies if c.get("session")]
        try:
            path = self._jar()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_bytes(dpapi.protect(json.dumps({"at": time.time(), "cookies": keep}).encode("utf-8")))
            atomic_replace(tmp, path)
        except OSError:
            return 0
        return len(keep)

    def _restore_session_cookies(self) -> int:
        """The session cookies kept at the last close, set again in the browser just started (none it has already).
        How many were set."""
        path, conn = self._jar(), self.conn
        if conn is None:
            return 0
        try:
            data = json.loads(dpapi.unprotect(path.read_bytes()).decode("utf-8"))
        except (OSError, ValueError):
            return 0
        if not isinstance(data, dict) or time.time() - float(data.get("at") or 0) > JAR_DAYS * 86400:
            path.unlink(missing_ok=True)   # a month old: those sessions have long ended on the sites' side
            return 0
        try:
            have = {(c.get("domain"), c.get("path"), c.get("name"))
                    for c in conn.send("Storage.getCookies", {}, timeout=5).get("cookies") or []}
        except CdpError:
            return 0
        add = [c for c in data.get("cookies") or [] if isinstance(c, dict)
               and (c.get("domain"), c.get("path"), c.get("name")) not in have]
        if not add:
            return 0
        try:
            conn.send("Storage.setCookies", {"cookies": add}, timeout=5)
            return len(add)
        except CdpError:   # one this browser version won't take: the others one by one
            n = 0
            for c in add:
                try:
                    conn.send("Storage.setCookies", {"cookies": [c]}, timeout=5)
                    n += 1
                except CdpError:
                    pass
            return n

    # ---- closing itself when the work is done ----------------------------------
    def claim(self) -> None:
        """The user opened the browser, kept it open, or Claude showed it to them: it stays until they close it."""
        with self.lock:
            if self.state == "running":
                self.owner = "user"
            self._set_closing(False)

    class _Hold:
        def __init__(self, b: "ManagedBrowser"):
            self.b = b

        def __enter__(self):
            with self.b.working_flip():
                self.b.holds += 1
            return self.b

        def __exit__(self, *exc):
            with self.b.working_flip():
                self.b.holds -= 1
                self.b.last_used = time.time()
            return False

    def hold(self) -> "ManagedBrowser._Hold":
        """`with browser.hold():` around work that uses the browser between commands (a scan, a check)."""
        return self._Hold(self)

    def in_use(self) -> bool:
        # work in the middle of a command (a posting read for a logo or a JD holds no `hold`): with no lock
        # shared any more, nothing else keeps the browser from closing under it
        if self.holds or self.acting_now:
            return True
        try:
            return bool(self.busy and self.busy())
        except Exception:  # noqa: BLE001
            return True

    def close_if_idle(self, after: float | None = None) -> bool:
        """Close a browser that work started once nothing uses it and `idle_close` seconds have passed since it last
        did; never one the user opened or was shown. For the last `CLOSE_WARNING` seconds the status says
        `closing`, so the window can offer to keep it open. The sign-ins stay in the profile. True when it closed."""
        with self.lock:
            if self.state != "running" or self.conn is None or self.conn.closed or self.owner != "work":
                return False
            if self.in_use():
                self.last_used = time.time()
                self._set_closing(False)
                return False
            wait = self.idle_close if after is None else after
            idle = time.time() - self.last_used
            if idle < wait:
                self._set_closing(idle >= wait - min(CLOSE_WARNING, wait / 2))
                return False
            self.stop()
            return True

    def _set_closing(self, on: bool) -> None:
        if self.closing != on:
            self.closing = on
            self._changed()

    def _close_when_done(self, conn: Connection) -> None:
        while self.conn is conn and not conn.closed and self.owner == "work":
            time.sleep(min(2.0, max(0.2, self.idle_close / 8)))
            try:
                if self.close_if_idle():
                    return
            except Exception:  # noqa: BLE001  closing is a courtesy; never break the browser over it
                pass
    # ---- the page being worked on ---------------------------------------------
    def _session(self) -> str:
        with self._shared():
            self.ensure()
            return self._session_locked()

    def _session_locked(self) -> str:
        self.last_used = time.time()
        assert self.conn is not None
        key = self.work
        tid = self.current
        if tid is None or tid not in self.pages or self._taken(tid, key):
            # no tab yet, or another piece of work is in it: a tab no other work has (the window's first), else a new
            # one, so a chat coming back to its tab finds its page there; past MAX_TABS, one whose work is done
            claimed = {t for k, t in self.tab_of.items() if k is not None and k != key}
            pages = [t for t in reversed(self.pages) if not self._taken(t, key)]
            if self.shown and key is not None:
                # the user can see the window: a chat's work opens a tab of its own and never takes the page the user
                # is on (user, 2026-11-30: the AI navigated away the careers page they were reading); that page stays
                # as it was in its tab. The new tab is in front, not in the background: a hidden tab isn't drawn and
                # its timers slow to once a second, so work there stalls (a recipe push timed out), and the user
                # watches and takes over there. Past MAX_TABS it reuses one left by finished work, never the window's
                # own, one the user opened, or the one in front.
                free = [t for t in pages if t in claimed and t != self.tab_of.get(None) and not self._in_front(t)] \
                    if len(self.pages) >= MAX_TABS else []
                tid = free[0] if free else self._new_tab()
            else:
                free = [t for t in [self.tab_of.get(None), *pages] if t in pages and t not in claimed]
                if not free and len(self.pages) >= MAX_TABS:
                    free = pages
                tid = free[0] if free else self._new_tab()
            self.current = tid
        if not (key or "").startswith("read:") and self.last_tab != tid:
            self.last_tab = tid
            self._changed()
        doing = getattr(self.local, "doing", None)
        if doing:
            self.handoff.doing(tid, doing)
        sid = self.sessions.get(tid)
        if sid is None:
            sid = self.conn.send("Target.attachToTarget", {"targetId": tid, "flatten": True})["sessionId"]
            self.sessions[tid] = sid
            self.conn.send("Page.enable", session=sid)
            if not (key or "").startswith("read:"):
                # what the page asks the network for: `browser.py requests` (finding a site's "who am I"), and the
                # sign-in traffic the bar mentions. Not on reading tabs, which only run their script and close.
                try:
                    self.conn.send("Network.enable", {"maxTotalBufferSize": 0, "maxResourceBufferSize": 0}, session=sid)
                    self.netlogs[sid] = NetLog()
                except CdpError:
                    pass
            if self.ua:
                try:
                    self.conn.send("Emulation.setUserAgentOverride", self.ua, session=sid)
                except CdpError:
                    pass   # it reads all the same, as itself
        return sid

    # what reaches the page as if a person did it: refused on a tab that is the user's, even halfway through a command
    # (the user takes over while the AI types: the next piece isn't typed)
    _INPUT = ("Input.", "Page.navigate", "DOM.setFileInputFiles")

    def _send(self, method: str, params: dict | None = None, timeout: float = 30.0) -> dict:
        assert self.conn is not None
        sid = self._session()
        if not method.startswith(self._INPUT):
            return self.conn.send(method, params, session=sid, timeout=timeout)
        tid = self.current
        self.handoff.gate(tid, self.work)
        start = time.time()
        try:
            return self.conn.send(method, params, session=sid, timeout=timeout)
        finally:
            if method.startswith("Input."):
                self.handoff.input_sent(tid, start, time.time())   # its clicks and keys are Resume Studio's, not the user's

    @contextlib.contextmanager
    def _doing(self, text: str):
        """What the AI is doing, for the bar on the page (set once the work's tab is known)."""
        self.local.doing = text
        tid = self.current
        if tid:
            self.handoff.doing(tid, text)
        try:
            yield
        finally:
            self.local.doing = None
            self.handoff.doing(self.current, None)

    def _context(self, sid: str) -> int:
        ctx = self.contexts.get(sid)
        if ctx is None:
            assert self.conn is not None
            frame = self.conn.send("Page.getFrameTree", session=sid)["frameTree"]["frame"]["id"]
            ctx = self.conn.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": WORLD,
                                                              "grantUniveralAccess": False}, session=sid)["executionContextId"]
            self.contexts[sid] = ctx
        return ctx

    def _js(self, call: str, *, by_value: bool = True, timeout: float = 30.0) -> Any:
        """Run `__rs.<call>` in the isolated world (installing it there first)."""
        with self._page():
            sid = self._session()
            assert self.conn is not None
            self._ask()
            for attempt in (0, 1):
                ctx = self._context(sid)
                try:
                    r = self.conn.send("Runtime.evaluate", {"expression": SNAPSHOT_JS + "\n;__rs." + call, "contextId": ctx,
                                                            "returnByValue": by_value, "awaitPromise": True}, session=sid,
                                       timeout=timeout)
                except CdpError as e:
                    if attempt == 0 and "context" in str(e).lower():
                        self.contexts.pop(sid, None)   # the page navigated: a new world
                        continue
                    raise BrowserError(str(e)) from e
                if r.get("exceptionDetails"):
                    d = r["exceptionDetails"]
                    text = ((d.get("exception") or {}).get("description") or d.get("text") or "").split("\n")[0]
                    raise BrowserError(text.removeprefix("Error: "))
                res = r.get("result") or {}
                return res.get("value") if by_value else res
            raise BrowserError("the page kept changing; try again")

    def _eval_page(self, expression: str, timeout: float = 30.0) -> Any:
        r = self._send("Runtime.evaluate", {"expression": expression, "returnByValue": True}, timeout=timeout)
        return (r.get("result") or {}).get("value")

    def _pause(self, lo: float = 0.25, hi: float = 0.7) -> None:
        if self.pace:
            time.sleep(random.uniform(lo, hi) * self.pace)

    def _ask(self, expression: str = "1", wait: float = 60.0) -> Any:
        """A short question to the page. Some pages (BOSS直聘's home) keep their main thread busy for many
        seconds while loading, and every script waits for it: keep asking until it answers, then say so
        rather than time out."""
        end = time.time() + wait
        while True:
            try:
                return self._eval_page(expression, timeout=5)
            except CdpError:
                if time.time() > end:
                    raise BrowserError(f"the page has been busy (its own scripts running) for {int(wait)} seconds and "
                                       "doesn't answer; run the command again in a moment, or open the page anew")

    def here(self) -> dict:
        with self._page():
            self._session()
            url = self._ask("location.href") or ""
            title = self._ask("document.title") or ""
            if self.current in self.pages:
                self.pages[self.current].update(url=url, title=title)
            return {"url": url, "title": title}

    def wait_loaded(self, timeout: float = 20.0) -> None:
        end = time.time() + timeout
        while time.time() < end:
            try:
                if self._eval_page("document.readyState", timeout=3) == "complete":
                    break
            except CdpError:   # busy loading: ask again
                pass
            time.sleep(0.2)
        time.sleep(0.4 if self.pace else 0.05)   # single-page apps render a moment after "load"

    # how much the page shows: its visible text and controls. A single-page app (campus.nio.com, `/#/`)
    # is "complete" with an empty body and draws itself a second or more later.
    _DRAWN_JS = ("(() => { const b = document.body; if (!b) return [0, 0];"
                 " return [(b.innerText || '').trim().length,"
                 " b.querySelectorAll('a[href],button,input,select,textarea,[role=button]').length]; })()")

    def wait_drawn(self, timeout: float = 10.0) -> bool:
        """Wait until the page shows something and has stopped changing (two equal readings in a row), at most
        `timeout` seconds. False: still nothing to show when the time ran out."""
        end = time.time() + timeout
        last = None
        while True:
            try:
                now = self._eval_page(self._DRAWN_JS, timeout=5)
            except CdpError:   # busy, or navigating: ask again
                now = None
            if isinstance(now, list) and now[0] > 0:
                if now == last:
                    return True
                last = now
            if time.time() >= end:
                return isinstance(last, list) and last[0] > 0
            time.sleep(0.3)

    # ---- what callers use ----------------------------------------------------
    def open(self, url: str, new_tab: bool = False) -> dict:
        if not url.startswith(("http://", "https://", "about:")):
            raise BrowserError("only http(s) addresses can be opened")
        if self.work is not None and self.user_tab_on(url):   # the user is on this site: work goes to their page,
            # never a second visit beside it
            self._join_user(url)
            new_tab = False
        with self._page(), self._doing(t("Opening {page}", page=_host(url))):
            self.ensure()
            assert self.conn is not None
            if new_tab:
                with self.lock:
                    self.current = self._new_tab()
            r = self._send("Page.navigate", {"url": url})
            if r.get("errorText"):
                raise BrowserError(f"couldn't open {url}: {r['errorText']}")
            self.wait_loaded()
            drawn = self.wait_drawn()
            here = self.here()
            if not drawn:
                here["note"] = EMPTY_NOTE
            return here

    def front(self) -> None:
        """Show the page being worked on (the user signs in there, or watches): a windowless browser is opened
        anew with a window first."""
        self.ensure(window=True)
        with self._page():
            self._send("Page.bringToFront")
            try:
                assert self.conn is not None
                win = self.conn.send("Browser.getWindowForTarget", {"targetId": self.current})
                if (win.get("bounds") or {}).get("windowState") == "minimized":
                    self.conn.send("Browser.setWindowBounds", {"windowId": win["windowId"], "bounds": {"windowState": "normal"}})
            except CdpError:
                pass

    def snapshot(self, within: str | None = None, max_chars: int = 60000) -> dict:
        with self._page(), self._doing(t("Reading the page")):
            here = self.here()
            arg = "null" if within is None else repr(str(within))
            r = self._js(f"snapshot({arg}, {int(max_chars)})")
            if not r["lines"] and within is None:   # not drawn yet: wait for it once, then read again
                self.wait_drawn()
                here = self.here()
                r = self._js(f"snapshot({arg}, {int(max_chars)})")
            out = {**here, "lines": r["lines"], "truncated": r["truncated"]}
            if not r["lines"] and within is None:
                out["lines"] = ["(" + EMPTY_NOTE + ")"]
            return out

    def text(self) -> dict:
        read = "document.body ? document.body.innerText : ''"
        with self._page(), self._doing(t("Reading the page")):
            txt = (self._eval_page(read) or "").strip()
            if not txt:
                self.wait_drawn()
                txt = (self._eval_page(read) or "").strip()
            return {**self.here(), "text": txt or "(" + EMPTY_NOTE + ")"}

    def run_script(self, script: str, timeout: float = 60.0) -> Any:
        """A read route's script on the open page: `async (h) => data`, where h are the helpers in
        snapshot.js. It runs in the isolated world (the page's own scripts never see it); the answer
        comes back as JSON."""
        body = ("helpers.sleep(0).then(async () => { const fn = (" + script + "\n);"
                " if (typeof fn !== 'function') throw new Error('the script must be a function: async (h) => ({...})');"
                " const out = await fn(__rs.helpers); return JSON.stringify(out === undefined ? null : out); })")
        with self._page(), self._doing(t("Reading the page")):
            raw = self._js(body, timeout=timeout)
        try:
            return json.loads(raw) if isinstance(raw, str) else raw
        except ValueError as e:
            raise BrowserError(f"the script's answer isn't JSON: {e}") from e

    # ---- what a write recipe (autofill/recipe.py) finds controls by: role and label, as snapshot.js names them ----
    def find(self, spec: dict) -> dict:
        """{ref, kind, name, secret, checked} of the one control `spec` names, or {error, seen}."""
        with self._page():
            return self._js(f"find({json.dumps(spec, ensure_ascii=False)})") or {"error": "not found"}

    def options(self, want: str | None = None, exclude: str | None = None) -> dict:
        """The choices an open picker shows: {texts, count, ref of the one whose text is `want`}."""
        with self._page():
            return self._js(f"options({json.dumps(want, ensure_ascii=False)}, {json.dumps(exclude)})") or {"texts": [], "ref": None}

    def focused(self) -> dict | None:
        with self._page():
            return self._js("focused()")

    def dialogs(self) -> list[dict]:
        """The dialogs open now: their names and what they flag (alerts, invalid fields)."""
        with self._page():
            return self._js("dialogs()") or []

    def read(self, ref: str) -> dict:
        with self._page():
            return self._js(f"read({int(ref)})")

    # ---- reading where nobody sees it -------------------------------------------
    # A browser with a window can't open a tab nobody sees: a new window shows (about:blank, then the page) before
    # it can be moved away, sits in the taskbar and Alt+Tab, and a tab in the user's window shows in its tab strip
    # (2026-12-17: postings read while the AI recorded a route flashed a window each). So while this one has a
    # window, a posting's page (read_page(unseen=True)) and a signed-out look go to a second browser of the same
    # kind with no window, closed a minute after its last read. It never gets this one's cookies: recruiting
    # systems hand out a new session token at each visit, and the second browser using the user's sign-in signed
    # them out of the first (立讯精密 on wecruit, the same day, at every click). A posting that shows nothing to a
    # visitor is read here, as before.
    def _background(self) -> "ManagedBrowser | None":
        if self.headless or not self.shown or self.conn is None or self.conn.closed:
            return None
        with self.lock:
            bg = getattr(self, "_bg", None)
            if bg is None:
                bg = self._bg = ManagedBrowser(self.profile_root / "background", self.log.with_name("browser-background.log"),
                                               prefer=self.kind or self.prefer, headless=True, pace=self.pace, idle_close=60.0)
            return bg

    # ---- one visit at a time on a site the user is on -----------------------------
    # Some recruiting systems keep one session per visit: 立讯精密 on wecruit (2026-12-18) signed the user out at their
    # next click when, a moment after they signed in, a check for updates read the site in a tab of its own. So while
    # the user has a tab open on a site, work there goes to that tab (a check or a push the user asked for, the AI) or
    # waits for them to leave it (a scan, a read nobody asked for); it never opens a second tab on the same site.
    def user_tab_on(self, url: str) -> str | None:
        """The tab the user has open on `url`'s site (the same registrable domain, which is what shares the sign-in),
        or None. Only a browser with a window has one."""
        if self.headless or not self.shown or self.state != "running" or self.conn is None or self.conn.closed:
            return None
        from .domains import url_domain
        dom = url_domain(url) if url.startswith(("http://", "https://")) else ""
        if not dom:
            return None
        # the user's: a tab no work opened (the window's own, one they opened themselves), or one work joined them in.
        # A tab a check or a chat opened stays its work's, even when that work is over
        theirs = {self.tab_of.get(None)} | {tid for tid, _ in list(self.joined.values())}
        works = {tid for k, tid in list(self.tab_of.items()) if k is not None} - theirs
        hits = [tid for tid, p in list(self.pages.items()) if p.get("type") == "page" and tid not in works
                and url_domain(str(p.get("url") or "")) == dom]
        for tid in (self.last_tab, self.tab_of.get(None)):
            if tid in hits:
                return tid
        return hits[0] if hits else None

    def wait_user_leaves(self, url: str, timeout: float = 600.0, step: float = 2.0) -> bool:
        """Wait while the user has `url`'s site open (work nobody is watching for: a scan); True once they left it."""
        end = time.monotonic() + timeout
        while self.user_tab_on(url):
            if time.monotonic() >= end:
                return False
            time.sleep(step)
        return True

    def _join_user(self, url: str) -> None:
        """This work goes to the page the user has open on `url`'s site instead of a tab of its own, and remembers the
        page they were on, which `give_back` returns to."""
        key = self.work
        if key is None:
            return
        tid = self.user_tab_on(url)
        if not tid or tid == self.current:
            return
        with self.lock:
            self.joined[key] = (tid, str((self.pages.get(tid) or {}).get("url") or ""))
            self.tab_of[key] = tid

    def give_back(self, key: str | None, restore: bool = True) -> None:
        """The work `key` is done with the user's page it joined: with `restore`, the page they were on opens again
        (a check read their résumé pages in it); the tab is theirs alone once more."""
        if key is None:
            return
        with self.lock:
            joined = self.joined.pop(key, None)
            if not joined or self.tab_of.get(key) != joined[0]:
                return
            self.tab_of.pop(key, None)
        tid, was = joined
        if restore and was.startswith(("http://", "https://")) and tid in self.pages \
                and str((self.pages.get(tid) or {}).get("url") or "") != was:
            with contextlib.suppress(Exception), self.acting(key):
                self.tab_of[key] = tid
                try:
                    self.open(was)
                finally:
                    self.tab_of.pop(key, None)

    def read_page(self, url: str, script: str, timeout: float = 60.0, unseen: bool = False,
                  enough: Callable[[Any], bool] | None = None, wait_user: bool = False) -> Any:
        """Run a read script on `url` in a tab of its own, in a window off the screen, then close it: reading a
        posting never takes the tab Claude or the user is working in, nor covers the screen. Off the screen,
        not minimized: a minimized window stops painting, and sites drawn by scripts (Feishu) then never
        draw the posting. `unseen`: while this browser has a window, read it as a visitor in the windowless one
        first, and here only when that answer isn't `enough`."""
        bg = self._background() if unseen else None
        if bg is not None:
            try:
                bg.ensure()
                got = bg.read_pages(url, [script], timeout=timeout)[0]
                if not isinstance(got, Exception) and (enough is None or enough(got)):
                    return got
            except BrowserError:
                pass
        out = self.read_pages(url, [script], timeout=timeout, wait_user=wait_user)[0]
        if isinstance(out, Exception):
            raise out
        return out

    def _href(self) -> str:
        try:
            return str(self._eval_page("location.href", timeout=5))
        except CdpError:   # mid-navigation, or gone: not the page that was opened
            return ""

    def _open_here(self, url: str, timeout: float) -> None:
        try:
            r = self._send("Page.navigate", {"url": url}, timeout=timeout)
        except CdpError as e:
            raise PageNotOpened(f"{url} didn't open: {e}") from e
        if r.get("errorText"):   # net::ERR_CONNECTION_TIMED_OUT and the like
            raise PageNotOpened(f"couldn't open {url}: {r['errorText']}")
        self.wait_loaded()

    def read_pages(self, url: str, scripts: list[str], timeout: float = 60.0, open_timeout: float = 30.0,
                   wait_user: bool = True) -> list[Any]:
        """read_page for several scripts on one address: the page opens once and they run one after another, so a
        route with 17 pages on one address opens it once, not 17 times. A script that took the page elsewhere
        gets it opened again for the next one. Each item is that script's answer, or the error it ran into: a
        script that fails is its trouble alone, and a page that doesn't open is PageNotOpened for each script
        it was to run. While the user has the site open (`user_tab_on`), a second tab never opens there: with
        `wait_user` this waits for them to leave it (a scan), else it is refused at once (a posting read for a JD)."""
        if not url.startswith(("http://", "https://")):
            raise BrowserError("only http(s) addresses can be opened")
        if self.user_tab_on(url) and not (wait_user and self.wait_user_leaves(url)):
            raise UserOnSite(t("The site is open in the browser. To keep you signed in there, it isn't read now; try again once you have left it"))
        out: list[Any] = []
        with self.lock:
            self.ensure()
            assert self.conn is not None
            tid = self._new_tab(newWindow=True, background=True)
        acting = self.acting(f"read:{tid}")
        acting.__enter__()
        with self._page():
            try:
                try:
                    win = self.conn.send("Browser.getWindowForTarget", {"targetId": tid})
                    self.conn.send("Browser.setWindowBounds", {"windowId": win["windowId"],
                                                               "bounds": {"left": -32000, "top": 0, "width": 1280, "height": 900}})
                except CdpError:
                    pass   # headless, or a browser that can't: it reads all the same
                self.current = tid
                opened = ""
                for script in scripts:
                    try:
                        if not opened or self._href() != opened:
                            self._open_here(url, open_timeout)
                            opened = self._href()
                        out.append(self.run_script(script, timeout=timeout))
                    except PageNotOpened as e:
                        out += [e] * (len(scripts) - len(out))
                        break
                    except (BrowserError, CdpError) as e:
                        out.append(e)
                return out
            finally:
                try:
                    if self.conn is not None:
                        self.conn.send("Target.closeTarget", {"targetId": tid})
                except CdpError:
                    pass
                with self.lock:
                    self.closed.add(tid)
                    self.pages.pop(tid, None)
                    sid = self.sessions.pop(tid, None)
                    if sid:
                        self.contexts.pop(sid, None)
                    self.current = None
                    self.work_locks.pop(f"read:{tid}", None)
                acting.__exit__(None, None, None)

    def run_signed_out(self, url: str, script: str, timeout: float = 30.0) -> Any:
        """`script` on `url` as a visitor who never signed in sees it: in a browser context of its own (no cookies, no
        storage), in a tab off the screen, closed afterwards. What a sign-in check must say "no" to."""
        if not url.startswith(("http://", "https://")):
            raise BrowserError("only http(s) addresses can be opened")
        bg = self._background()
        if bg is not None:
            try:
                bg.ensure()
            except BrowserError:
                bg = None
        if bg is not None:
            return bg.run_signed_out(url, script, timeout=timeout)
        with self.lock:
            self.ensure()
            assert self.conn is not None
            ctx = self.conn.send("Target.createBrowserContext", {"disposeOnDetach": True})["browserContextId"]
            try:
                tid = self._new_tab(browserContextId=ctx, newWindow=True, background=True)
            except CdpError:
                self.conn.send("Target.disposeBrowserContext", {"browserContextId": ctx})
                raise
        key = f"read:{tid}"
        try:
            with self.acting(key), self._page():
                try:
                    win = self.conn.send("Browser.getWindowForTarget", {"targetId": tid})
                    self.conn.send("Browser.setWindowBounds", {"windowId": win["windowId"],
                                                               "bounds": {"left": -32000, "top": 0, "width": 1280, "height": 900}})
                except CdpError:
                    pass   # headless: there is no window to move
                self.current = tid
                self._open_here(url, timeout)
                return self.run_script(script, timeout=timeout)
        finally:
            with self.lock:
                for call, params in (("Target.closeTarget", {"targetId": tid}), ("Target.disposeBrowserContext", {"browserContextId": ctx})):
                    try:
                        if self.conn is not None:
                            self.conn.send(call, params)
                    except CdpError:
                        pass
                self.closed.add(tid)
                self.pages.pop(tid, None)
                sid = self.sessions.pop(tid, None)
                if sid:
                    self.contexts.pop(sid, None)
                self.tab_of.pop(key, None)
                self.work_locks.pop(key, None)

    def _mouse_click(self, x: float, y: float, count: int = 1) -> None:
        base = {"x": x, "y": y, "button": "left", "clickCount": count}
        self.handoff.tap(self.current, x, y)   # the bar shows where the AI clicks
        self._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        self._send("Input.dispatchMouseEvent", {"type": "mousePressed", **base})
        self._send("Input.dispatchMouseEvent", {"type": "mouseReleased", **base})

    def _mouse_move(self, x: float, y: float) -> None:
        self._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})

    def _reveal(self, ref: str) -> bool:
        """A control the site shows only while the mouse is over its row: put the mouse there, as a person would.
        True when it had to (and it showed)."""
        h = self._js(f"hoverPoint({int(ref)})")
        if not h:
            return False
        self._mouse_move(h["x"], h["y"])
        for _ in range(10):
            time.sleep(0.05)
            if self._js(f"isShown({int(ref)})"):
                return True
        raise BrowserError(f"ref {ref} stayed hidden with the mouse over its part of the page; "
                           "take a new snapshot, or hover a nearer ref first")

    def hover(self, ref: str) -> dict:
        with self._page(), self._doing(t("Pointing at an element")):
            what = self._js(f"target({int(ref)})")
            self.handoff.through(self.current)
            self.handoff.doing(self.current, t("Pointing at {what}", what=_said(what)))
            if not self._reveal(ref):
                p = self._js(f"point({int(ref)})")
                self._mouse_move(p["x"], p["y"])
            self._pause(0.2, 0.4)
            return {**self.here(), "target": what}

    def click(self, ref: str) -> dict:
        with self._page(), self._doing(t("Clicking")):
            what = self._js(f"target({int(ref)})")
            self.handoff.through(self.current)   # the bar never stands between the AI and what it clicks
            self.handoff.doing(self.current, t("Clicking {what}", what=_said(what)))
            self._reveal(ref)
            p = self._js(f"point({int(ref)})")
            self._pause(0.1, 0.3)
            self._mouse_click(p["x"], p["y"])
            self._pause()
            self.wait_loaded(8)
            out = {**self.here(), "target": what}
            if p.get("covered"):
                out["note"] = f"another element was on top at that spot: {p['covered']}"
            return out

    def key(self, combo: str) -> None:
        """'Enter', 'ctrl+a', 'shift+Tab', a single character…"""
        parts = combo.split("+")
        mods = sum(MODIFIERS.get(m.lower(), 0) for m in parts[:-1])
        name = parts[-1]
        if name in KEYS:
            key, code, vk, text = KEYS[name]
        elif len(name) == 1:
            key, code, vk, text = name, ("Key" + name.upper()) if name.isalpha() else "", ord(name.upper()), name
        else:
            raise BrowserError(f"unknown key {name!r}; use one of: {', '.join(KEYS)} or a single character")
        if mods & ~8:   # with ctrl / alt / meta the key is a command, not text
            text = ""
        down = {"type": "keyDown" if text else "rawKeyDown", "key": key, "code": code, "windowsVirtualKeyCode": vk,
                "modifiers": mods}
        if text:
            down["text"] = text
        self._send("Input.dispatchKeyEvent", down)
        self._send("Input.dispatchKeyEvent", {"type": "keyUp", "key": key, "code": code, "windowsVirtualKeyCode": vk,
                                              "modifiers": mods})

    def press(self, combo: str) -> dict:
        with self._page(), self._doing(t("Pressing {combo}", combo=combo)):
            self.key(combo)
            self._pause()
            return self.here()

    def type(self, ref: str, text: str, clear: bool = True, stay: bool = False) -> dict:
        """Click into the field, empty it (select all + delete), type `text` as real input, then leave the field the
        way a person goes on to the next one: a site may take the text into what it saves only on blur. `stay` (and
        any combobox) keeps the focus, for a box whose suggestions are picked next."""
        with self._page(), self._doing(t("Typing")):
            k = self._js(f"kind({int(ref)})")
            if k not in ("textbox", "combobox"):
                raise BrowserError(f"ref {ref} is a {k or 'element'}, not a text field")
            what = self._js(f"target({int(ref)})")
            self.handoff.through(self.current)
            self.handoff.doing(self.current, t("Typing in {what}", what=_said(what)))   # where, never what
            p = self._js(f"point({int(ref)})")
            self._mouse_click(p["x"], p["y"])
            self._js(f"focus({int(ref)})")
            if clear:
                self.key("ctrl+a")
                self.key("Backspace")
            # a rich editor (contenteditable) takes a new line as Enter; a textarea takes "\n" as text
            chunks = text.split("\n") if self._js(f"rich({int(ref)})") else [text]
            for i, part in enumerate(chunks):
                if i:
                    self.key("Enter")
                for j in range(0, len(part), 24):   # in pieces, a little like typing
                    self._send("Input.insertText", {"text": part[j:j + 24]})
                    if self.pace:
                        time.sleep(random.uniform(0.02, 0.06) * self.pace)
            self._pause()
            got = self._js(f"read({int(ref)})")
            out = {**self.here(), "value": got["value"], "target": what}
            if got["value"].replace("\r", "").strip() != text.replace("\r", "").strip():
                out["note"] = "the field now holds something other than what was typed (the site may format or limit it)"
            if not stay and k != "combobox":
                self._js(f"leave({int(ref)})")
                self._pause(0.2, 0.4)
                try:
                    after = self._js(f"read({int(ref)})")["value"]
                except BrowserError:   # the field went away on leaving it (a row that closes itself)
                    after = got["value"]
                if after != got["value"]:
                    out["note"] = (out.get("note", "") + "; " if out.get("note") else "") + \
                        f"on leaving the field the site changed it to {json.dumps(after, ensure_ascii=False)}"
            return out

    def select(self, ref: str, option: str) -> dict:
        with self._page(), self._doing(t("Choosing an option")):
            what = self._js(f"target({int(ref)})")
            self.handoff.doing(self.current, t("Choosing in {what}", what=_said(what)))
            r = self._js(f"choose({int(ref)}, {option!r})")
            self._pause()
            return {**self.here(), "value": r["value"], "target": what}

    def scroll(self, ref: str | None = None, dy: int = 600) -> dict:
        with self._page(), self._doing(t("Scrolling the page")):
            if ref:
                self._js(f"point({int(ref)})")
            else:
                self._eval_page(f"window.scrollBy(0, {int(dy)})")
            self._pause(0.2, 0.4)
            return self.here()

    def upload(self, ref: str, files: list[str]) -> dict:
        with self._page(), self._doing(t("Uploading a file")):
            if self._js(f"kind({int(ref)})") != "file":
                raise BrowserError(f"ref {ref} is not a file field")
            obj = self._js(f"el({int(ref)})", by_value=False)
            self._send("DOM.setFileInputFiles", {"files": files, "objectId": obj["objectId"]})
            self._pause()
            return {**self.here(), "target": self._js(f"target({int(ref)})")}

    def screenshot(self, path: Path, full: bool = False) -> dict:
        with self._page(), self._doing(t("Taking a screenshot")):
            params: dict[str, Any] = {"format": "png"}
            if full:
                params["captureBeyondViewport"] = True
            try:
                self._session()
                with self.handoff.hidden(self.current):   # the page as the site draws it, without the bar
                    data = self._send("Page.captureScreenshot", params, timeout=20)["data"]
            except CdpError:
                if not self.shown:   # no window to be minimized: a page still drawing, so wait and try once more
                    time.sleep(1.0)
                    data = self._send("Page.captureScreenshot", params, timeout=30)["data"]
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(base64.b64decode(data))
                    return {**self.here(), "path": str(path)}
                # a minimized window draws nothing to capture: show it, then try once more
                self.front()
                time.sleep(0.5)
                data = self._send("Page.captureScreenshot", params, timeout=30)["data"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(base64.b64decode(data))
            return {**self.here(), "path": str(path)}

    def cookies(self) -> list[dict]:
        """The cookies the browser would send to the page open in this work's tab (name, value, domain, httpOnly…)."""
        with self._page():
            url = self.here()["url"]
            if not url.startswith(("http://", "https://")):
                return []
            return list(self._send("Network.getCookies", {"urls": [url]}, timeout=10).get("cookies") or [])

    def requests(self, since: float = 0.0, api_only: bool = True) -> list[dict]:
        """What the page in this work's tab asked the network for lately (newest last): its API calls, or with
        `api_only` False everything (scripts, pictures). Each: url, method, type, status, mime, at."""
        with self._page():
            self._session()
            log = self.netlogs.get(self.sessions.get(self.current or "") or "")
            return [] if log is None else log.recent(since, api_only)

    def tabs(self) -> list[dict]:
        self.ensure()
        return [{"index": i, "url": p.get("url", ""), "title": p.get("title", ""), "current": tid == self.current}
                for i, (tid, p) in enumerate(self.pages.items())]

    def use_tab(self, index: int) -> dict:
        with self._page(), self.lock:
            self.ensure()
            ids = list(self.pages)
            if not 0 <= index < len(ids):
                raise BrowserError(f"there is no tab {index}")
            if self._taken(ids[index], self.work):
                raise BrowserError(f"other work (another chat, or a check) is using tab {index} right now; "
                                   "stay in your own tab, or open a new one with `open <url> --new-tab`")
            self.current = ids[index]
            return self.here()

    def back(self) -> dict:
        with self._page(), self._doing(t("Going back a page")):
            self._eval_page("history.back()")
            self.wait_loaded(10)
            return self.here()
