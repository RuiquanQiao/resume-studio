"""Shared fixtures. Temp files live under <repo>/.cache (see pytest.ini), never in the system temp."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SAMPLE = ROOT / "examples" / "resume.sample.yaml"

from core import relocate  # noqa: E402

relocate._recycle = lambda p: False   # what a test moves is deleted, never put into the recycle bin of whoever runs it
FAKE = Path(__file__).resolve().parent / "fake_claude.py"

PYTEST_CACHE = ROOT / ".cache" / "pytest"   # every run's --basetemp sits in here (see pytest.ini)


LEFT_OVER = 2 * 3600   # seconds: longer than any run takes, so what is older belongs to no run


def remove(folder: Path, wait: float = 5):
    """Remove a folder a program just closed was using: Windows lets go of its files a moment later, and does not
    delete a read-only file (git's objects) until it is made writable."""
    def writable(fn, path, _):
        try:
            os.chmod(path, 0o700)
            fn(path)
        except OSError:
            pass
    end = time.time() + wait
    while folder.exists():
        shutil.rmtree(folder, onexc=writable)
        if time.time() > end:
            return
        time.sleep(0.1)


def pytest_configure(config):
    """Keep every temp file of the run (and of tools it starts) inside the repo, and let nothing pile up.

    A run's TMP is <basetemp>.tmp, emptied at the start like the basetemp itself. Runs side by side
    pass their own --basetemp=.cache/pytest/<name>; a run in which everything
    passed removes both when it ends, and what a failed or killed run left goes after two hours."""
    if sys.platform == "win32" and not os.environ.get("CI"):
        # on someone's own computer the tests take only the time its other programs leave; what a process of this
        # class starts (servers, the browser, LaTeX) is in it too
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetCurrentProcess.restype, k.SetPriorityClass.argtypes = ctypes.c_void_p, (ctypes.c_void_p, ctypes.c_uint32)
        k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)   # BELOW_NORMAL_PRIORITY_CLASS
    base = Path(config.option.basetemp or PYTEST_CACHE / "main").resolve()
    tmp = base.with_name(base.name + ".tmp")
    PYTEST_CACHE.mkdir(parents=True, exist_ok=True)
    if base.parent == PYTEST_CACHE.resolve():
        old = time.time() - LEFT_OVER
        for p in PYTEST_CACHE.iterdir():
            if p not in (base, tmp) and p.stat().st_mtime < old:
                remove(p, 0) if p.is_dir() else p.unlink(missing_ok=True)
    end_browsers(base)   # an earlier run cut short leaves its browsers holding files in here
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    for k in ("TMP", "TEMP", "TMPDIR"):
        os.environ[k] = str(tmp)


FAILURES = ROOT / "tests" / "artifacts" / "failures"

# The window's own requests, counted by the page (page.add_init_script(COUNT_REQUESTS)), so a test can wait until the
# window has done what it does on its own (quiet) instead of a fixed pause. The events' stream is no fetch.
COUNT_REQUESTS = """(() => {
  let n = 0; const f = window.fetch;
  const out = new Map();   // what is on its way and since when, for a failed test's report
  window.__net = { busy: () => n, last: 0, out: () => [...out.values()].map((x) => `${x.what} ${Math.round(performance.now() - x.at)} ms`) };
  window.fetch = function (...a) {
    const id = {}; n++; out.set(id, { what: `${(a[1] || {}).method || "GET"} ${a[0]}`, at: performance.now() });
    return f.apply(this, a).finally(() => { n--; out.delete(id); window.__net.last = performance.now(); }); };
})();"""


def quiet(pg, timeout: float = 60000):
    """The window is started (its chats loaded, its events connected and caught up) and no request of its own has
    been in flight for 400 ms: whatever a load or a refresh was going to draw has been drawn. A state written into
    the window before that was drawn over (CI 2026-12-01), and a fixed pause was too short on a busy machine."""
    pg.wait_for_function("""() => typeof ui !== 'undefined' && ui.started && window.__net && window.__net.busy() === 0
                                  && performance.now() - window.__net.last > 400""", polling=100, timeout=timeout)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """A failed test that drives the window leaves what each of its pages showed: a screenshot and the page's text,
    in tests/artifacts/failures/ (CI keeps them with its logs, so a failure there can be seen, not guessed)."""
    outcome = yield
    rep = outcome.get_result()
    if rep.when != "call" or not rep.failed:
        return
    pages = []
    for v in (getattr(item, "funcargs", None) or {}).values():
        if hasattr(v, "screenshot") and hasattr(v, "url"):         # a Playwright page
            pages.append(v)
        elif hasattr(v, "pages") and hasattr(v, "new_page"):       # a browser context
            pages.extend(v.pages)
    name = re.sub(r"[^\w.-]+", "_", item.name)[:120]
    # the server's side: each chat as the server holds it (did a card reach it?), and what the fake Claude was sent
    server = (getattr(item, "funcargs", None) or {}).get("server")
    try:
        if server is not None and hasattr(server, "req"):
            FAILURES.mkdir(parents=True, exist_ok=True)
            listing = server.req("GET", "/api/chats")[1]
            chats = {c["id"]: server.req("GET", f"/api/chats/{c['id']}")[1] for c in (listing.get("chats") or [])[:5]}
            (FAILURES / f"{name}-chats.json").write_text(json.dumps(chats, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            # how many pages the server's events go to now (0: none listens, so nothing told reaches a window)
            bus = getattr(getattr(getattr(server, "inst", None), "app", None), "bus", None)
            if bus is not None:
                (FAILURES / f"{name}-events.txt").write_text(f"listeners: {bus.listeners()}\n", encoding="utf-8")
        # the server runs in this process: what each of its threads is doing (a request that never answered is in here)
        names = {th.ident: th.name for th in threading.enumerate()}
        (FAILURES / f"{name}-threads.txt").write_text("\n".join(
            f"--- {names.get(k, k)}\n" + "".join(traceback.format_stack(v)) for k, v in sys._current_frames().items()), encoding="utf-8")
        log = os.environ.get("FAKE_CLAUDE_LOG")
        for f in Path(log).parent.glob(Path(log).name + "*") if log else []:
            shutil.copy(f, FAILURES / f"{name}-{f.name}")
    except Exception:  # noqa: BLE001 - diagnostics only
        pass
    for i, pg in enumerate(dict.fromkeys(pages)):
        try:
            FAILURES.mkdir(parents=True, exist_ok=True)
            pg.screenshot(path=str(FAILURES / f"{name}-{i}.png"), timeout=5000)
            (FAILURES / f"{name}-{i}.txt").write_text(pg.url + "\n\n" + pg.inner_text("body", timeout=5000), encoding="utf-8")
            # the page's own side: the chat it shows, whether its events are connected, how many chat events came
            state = pg.evaluate("""() => typeof ui === 'undefined' ? null : { started: !!ui.started, chat: ui.chat.id,
                running: ui.chat.running, live: ui.chat.live ? ui.chat.live.blocks.length : null,
                events: ui.events ? ['connecting', 'open', 'closed'][ui.events.readyState] : 'none', chatEvents: ui.chatEvents || 0,
                requests: window.__net && window.__net.out ? window.__net.out() : null }""")
            (FAILURES / f"{name}-{i}-state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:  # noqa: BLE001 - a page already closed or stuck: the report still stands
            pass


@pytest.hookimpl(trylast=True)   # after the servers and browsers of the whole run are closed
def pytest_sessionfinish(session, exitstatus):
    base = Path(session.config.option.basetemp or PYTEST_CACHE / "main").resolve()
    end_browsers(base)
    if exitstatus == 0 and base.parent == PYTEST_CACHE.resolve():
        remove(base)
        remove(base.with_name(base.name + ".tmp"))


def browsers_in(base: Path) -> list[tuple[int, str]]:
    """(pid, command line) of every Chrome / Edge / chrome-headless-shell process started on a profile inside this
    run's temp folders or one of this run's e2e profiles (e2e_browser)."""
    if os.name != "nt":
        return []
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' or Name='chrome.exe' or "
          "Name='chrome-headless-shell.exe'\" | ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=30,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    marks = [str(base).lower(), str(base.with_name(base.name + ".tmp")).lower(), *(str(p).lower() for p in _OUR_PROFILES)]
    found = []
    for line in out.splitlines():
        pid, _, cmd = line.partition("\t")
        if pid.strip().isdigit() and any(m in cmd.lower() for m in marks):
            found.append((int(pid), cmd))
    return found


def end_browsers(base: Path) -> None:
    """Close every browser this run's tests started and left behind (a test that failed before closing its own, a
    group cut short): each one left open keeps processes running and, for Edge, tiles in Alt+Tab. Only this run's
    own: groups running side by side have temp folders of their own. Looked for again until none is left: a browser
    still starting adds a process after the list was made (CI, 2026-12-22)."""
    for _ in range(5):
        left = browsers_in(base)
        if not left:
            return
        for pid, _cmd in left:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)


def _playwright_disabled_features() -> list[str]:
    """The features Playwright turns off for every Chromium it starts. A second --disable-features would replace
    them (only the last switch counts), so EDGE_ARGS adds to this list instead. Read from Playwright's own code;
    fails loudly, rather than dropping the list, if a new version keeps it elsewhere."""
    import playwright

    lib = Path(playwright.__file__).parent / "driver" / "package" / "lib"
    for js in sorted(lib.rglob("*.js")):
        text = js.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"disabledFeatures\s*=\s*\[(.*?)\]", text, re.S)
        if m:
            body = re.sub(r"//[^\n]*", "", m.group(1))
            return re.findall(r"\"([A-Za-z0-9_]+)\"", body)
    raise RuntimeError(f"Playwright's list of disabled features was not found under {lib}")


PROFILES = ROOT / ".cache" / "pw-profiles"   # the e2e browsers' profiles: one new folder per browser per run
_OUR_PROFILES: list[Path] = []                # this run's, for end_browsers


def headless_shell() -> Path | None:
    """The newest chrome-headless-shell in puppeteer's machine-wide cache (shared by every project here; installed with
    `npx @puppeteer/browsers install chrome-headless-shell@stable --path ~/.cache/puppeteer`). Unlike Edge or Chrome
    in headless mode it creates no top-level window, so a test run puts nothing in Alt+Tab."""
    cache = Path(os.environ.get("PUPPETEER_CACHE_DIR") or Path.home() / ".cache" / "puppeteer") / "chrome-headless-shell"
    if not cache.is_dir():
        return None
    exe = "chrome-headless-shell.exe" if os.name == "nt" else "chrome-headless-shell"

    def version(d: Path) -> tuple[int, ...]:
        parts = d.name.rsplit("-", 1)[-1].split(".")
        return tuple(int(x) for x in parts) if len(parts) == 4 and all(x.isdigit() for x in parts) else ()

    for d in sorted((d for d in cache.iterdir() if d.is_dir() and version(d)), key=version, reverse=True):
        for found in d.glob(f"*/{exe}"):
            return found
    return None


# The app under test drives chrome-headless-shell too, never the user's installed Chrome: a scan, a check or a page
# opened by a test with an address it had not stubbed started that one, twice in a night (2026-12-24). A test about
# Chrome or Edge themselves names its browser.
if headless_shell():
    os.environ.setdefault("RESUME_STUDIO_BROWSER", str(headless_shell()))
    os.environ.setdefault("RESUME_STUDIO_BROWSER_HEADLESS", "1")


@contextlib.contextmanager
def e2e_browser(p, name: str, **options):
    """A persistent Playwright context for the e2e tests: chrome-headless-shell when the machine has one, else
    Microsoft Edge on Windows (whose headless mode leaves a hidden window in Alt+Tab while it runs) or Playwright's
    own Chromium elsewhere. Its profile is a new folder under .cache/pw-profiles, so two runs in one checkout never
    share one, and the browser is closed and the folder removed even when a test fails."""
    PROFILES.mkdir(parents=True, exist_ok=True)
    old = time.time() - LEFT_OVER                 # a run killed outright leaves its folder
    for d in PROFILES.iterdir():
        if d.stat().st_mtime < old:
            remove(d, 0)
    profile = Path(tempfile.mkdtemp(prefix=f"{name}-", dir=PROFILES))
    _OUR_PROFILES.append(profile)
    shell = headless_shell()
    if shell:
        where = {"executable_path": str(shell)}
    elif os.name == "nt":
        print("chrome-headless-shell not found: using Edge, whose headless windows show in Alt+Tab while tests run",
              file=sys.stderr)
        where = {"channel": "msedge"}
    else:
        where = {}
    ctx = p.chromium.launch_persistent_context(str(profile), headless=True, args=edge_args(),
                                               viewport={"width": 1440, "height": 900}, **where, **options)
    try:
        yield ctx
    finally:
        try:
            ctx.close()
        finally:
            remove(profile)


def edge_args() -> list[str]:
    """Extra arguments for the tests' Playwright browsers: Playwright's disabled features plus Edge's Alt+Tab
    tabs (core.browser.NO_ALT_TAB), in one switch."""
    from core.browser import NO_ALT_TAB_FEATURE

    return ["--disable-features=" + ",".join([*_playwright_disabled_features(), NO_ALT_TAB_FEATURE])]


# The interface follows the computer's language; pin it so the suite runs the same on every
# machine. Most UI assertions are written against the Chinese catalog (the sample file is
# bilingual); test_i18n.py covers English, fallback and switching.
os.environ["RESUME_STUDIO_LANG"] = "zh-CN"
# companies' logos come from their sites over the network; tests that want it hand in a finder
os.environ["STUDIO_LOGOS"] = "off"
# places the list doesn't know are looked up on OpenStreetMap; tests that want it hand in what it answers
os.environ["STUDIO_PLACES"] = "off"
# no warming of the postings at startup (jobhunt/api.py `warm`): a test reads what it just wrote, on its own thread
os.environ["STUDIO_WARM"] = "off"
# whether a careers site is on 北森 is asked of the site itself; tests' made-up sites are never asked
os.environ["STUDIO_BEISEN_DETECT"] = "off"
# and whether it is a Feishu tenant on its own domain, the same way
os.environ["STUDIO_FEISHU_DETECT"] = "off"
# and whether it is a HotJob portal
os.environ["STUDIO_HOTJOB_DETECT"] = "off"
# and whether it is one of 阿里's talent sites
os.environ["STUDIO_ALITALENT_DETECT"] = "off"
# and which of career-ops' providers (jobs/vendor/career-ops) reads it: tests that want them say so
os.environ["STUDIO_PROVIDERS"] = "off"
# and whether a route's scripts read with no browser (jobhunt/replay.py starts node): tests that want it say so
os.environ["STUDIO_REPLAY"] = "off"
# and whether GitHub has a newer employer directory (jobhunt/directory.py): tests hand in what it answers
os.environ["STUDIO_DIRECTORY_UPDATE"] = "off"
# and what the listed companies are worth today (jobhunt/quotes.py): tests hand in what the exchange answers
os.environ["STUDIO_QUOTES"] = "off"
# the user's own Claude Code settings (a model picked there, say) never reach the fake one's answers
os.environ["CLAUDE_CONFIG_DIR"] = str(ROOT / ".cache" / "claude-config")
os.environ.pop("ANTHROPIC_MODEL", None)
# the other agents (Codex, Qwen Code, Pi, DeepSeek Harness) are never the user's real ones: tests/fake_agents.py
FAKE_AGENTS = Path(__file__).resolve().parent / "fake_agents.py"
for _id, _proto in (("codex", "codex"), ("qwen", "acp"), ("pi", "pi"), ("dsh", "acp")):
    os.environ[f"STUDIO_{_id.upper()}_CMD"] = json.dumps([sys.executable, str(FAKE_AGENTS), _proto])


@pytest.fixture
def data_file(tmp_path: Path) -> Path:
    target = tmp_path / "resume.yaml"
    shutil.copyfile(SAMPLE, target)
    return target


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch) -> Path:
    """Route Claude Code calls to tests/fake_claude.py and return its call log."""
    log = tmp_path / "claude-calls.jsonl"
    monkeypatch.setenv("STUDIO_CLAUDE_CMD", json.dumps([sys.executable, str(FAKE)]))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("STUDIO_NO_SHELL", "1")
    return log


def calls(log: Path) -> list[dict]:
    from fake_log import read_log   # whole lines, read again if the writer's lock refuses it for a moment
    return read_log(log)


class Server:
    def __init__(self, inst, httpd, url):
        self.inst, self.httpd, self.url = inst, httpd, url

    def req(self, method: str, path: str, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        r = urllib.request.Request(self.url + path.lstrip("/"), data=data, method=method,
                                   headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if resp.headers.get_content_type() == "application/json" else raw)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def wait_idle(self, chat_id: str, timeout: float = 15) -> None:
        end = time.time() + timeout
        while time.time() < end:
            if not self.inst.chats.busy(chat_id):
                return
            time.sleep(0.05)
        raise TimeoutError("chat still running")


FAKE_WEB = Path(__file__).resolve().parent / "fake_web.py"


def fake_web(progress, rebuild: bool = False):
    """Stands in for CareerOps.web(): no npm, no build; tests/fake_web.py plays the web interface."""
    from core.webhost import WebSpec

    for step in ("web_deps", "web_build"):
        progress(step, "running")
        progress(step, "done")
    return WebSpec(argv=[sys.executable, str(FAKE_WEB), "{port}"], cwd=FAKE_WEB.parent, ready_timeout=20)


@pytest.fixture
def server(data_file: Path, fake_claude: Path):
    from resume.app import create_app

    inst = create_app(data_file, watch_interval=0.15, prefs_dir=data_file.parent / "local")
    inst.jobtool.web = fake_web   # never npm / next build in the suite
    inst.chats.probe = lambda hosts: []   # a quiet reply never reaches the real network from the suite
    # scripts/check.py runs the groups side by side, each on a port of its own
    httpd, url = inst.app.start_background(port=int(os.environ.get("STUDIO_TEST_PORT") or 18765))
    inst.url["url"] = url
    yield Server(inst, httpd, url)
    inst.shutdown()
    httpd.stop()
