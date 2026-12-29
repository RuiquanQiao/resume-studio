"""Assemble the Resume Studio server. Used by scripts/studio.py and by the tests."""
from __future__ import annotations

import json
import os
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from autofill import api as autofill_api
from core import dialogs, i18n, places, startgate
from core.browser import ManagedBrowser
from core.agents import AgentHub
from core.chat import ChatRunner, ChatStore
from core.codeguard import CodeGuard
from core.server import App, HttpError, TextResponse, running_instance
from core.watcher import FileWatcher, SignatureWatcher
from core.webhost import WebHost
from jobhunt import api as hunt_api
from jobs import api as jobs_api
from jobs import career_ops
from jobs.base import JobTool
from plugins import api as plugins_api
from studyplan import api as plan_api
from interview import api as interview_api

from . import api, datafolder, prompts, storage, turncheck
from .evidence import EvidenceTracker
from .render import fonts
from .service import Studio

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


# what Settings → Appearance offers (web/looks.js draws it, web/looks.css and style.css hold the values); the first of
# each is what the window wears until something is picked
LOOKS = {"look": ("notion", "linear", "pi", "things", "studio"),
         "theme": ("system", "light", "dark", "sepia", "mint"),
         "text": ("md", "sm", "lg")}


@dataclass
class Instance:
    app: App          # the app the HTTP server was bound to; after a switch it forwards to the new one
    studio: Studio
    chats: ChatRunner
    identity: dict
    watcher: FileWatcher
    focus: dict = field(default_factory=dict)   # {"fn": callable} — how to bring the UI to front
    attention: dict = field(default_factory=dict)   # {"fn": callable} — flash the window's taskbar button
    url: dict = field(default_factory=dict)     # {"url": str} once bound
    dialog: dict = field(default_factory=dict)  # {"fn": callable(kind, start)} — the window's own picker
    agents: AgentHub | None = None
    # {"fn": callable(old_studio, new_studio)} — the launcher moves its server.json along
    switched: dict = field(default_factory=dict)
    titlebar: dict = field(default_factory=dict)   # {"on": True} once the window's header row is its title bar
    ready: dict = field(default_factory=dict)      # {"fn": callable} — the page has drawn: show the window
    asked: dict = field(default_factory=dict)      # {"fn": callable(step)} — how far the page has come (core/startlog.py)
    window: bool = False
    prefs: i18n.Prefs | None = None
    jobtool: JobTool | None = None             # the job-posting tool (per computer, survives data switches)
    jobs_watcher: SignatureWatcher | None = None
    plan_watcher: SignatureWatcher | None = None   # the plan's files (Claude writes them straight)
    interview_watcher: SignatureWatcher | None = None   # the interviews' file (Claude writes it straight)
    plugins: Any = None                            # plugins.registry.Registry (docs/PLUGINS.md)
    fill: Any = None                               # autofill.service.Autofill: platforms' and companies' profiles
    plugins_watcher: SignatureWatcher | None = None   # the plugins' records (the AI writes them straight)
    web: WebHost | None = None                 # the tool's own web interface, hosted in the window
    browser: ManagedBrowser | None = None      # the browser Autofill drives (its own profile, per computer)

    def stop(self) -> None:
        """Before switching to another data file (the hosted web interface keeps running)."""
        self.chats.cancel_all()
        if self.agents:
            self.agents.stop()
        self.watcher.stop()
        if self.jobs_watcher:
            self.jobs_watcher.stop()
        if self.plan_watcher:
            self.plan_watcher.stop()
        if self.interview_watcher:
            self.interview_watcher.stop()
        if self.plugins_watcher:
            self.plugins_watcher.stop()
        hunt = getattr(self, "hunt", None)   # set once the job hunt is registered
        if hunt and hunt.logo_watcher:
            hunt.logo_watcher.stop()

    def shutdown(self) -> None:
        """At exit."""
        self.stop()
        if self.web:
            self.web.shutdown()
        if self.browser:
            self.browser.stop()


def create_app(data_path: str | Path, *, window: bool = False, watch_interval: float = 0.5,
               prefs_dir: str | Path | None = None) -> Instance:
    """prefs_dir: where this computer's app preferences live (core/places.py)."""
    local = Path(prefs_dir) if prefs_dir else places.local_home()
    inst = Instance(App(static_dir=WEB), None, None, {}, None, window=window,  # type: ignore[arg-type]
                    prefs=i18n.Prefs(local))
    # career-ops installs next to the app's own preferences
    inst.jobtool = career_ops.CareerOps(inst.prefs, home=local / "providers" / "career-ops",
                                        cache=ROOT / ".cache", skill_md=prompts.SKILL_MD)
    inst.web = WebHost(inst.jobtool.id, local / "logs" / f"{inst.jobtool.id}-web.log",
                       window_ports=lambda: _ports(inst.url.get("url")))
    # sign-ins live in this profile, next to the app's own preferences; tests run it headless and unhurried
    inst.browser = ManagedBrowser(local / "browser", local / "logs" / "browser.log",
                                  headless=os.environ.get("RESUME_STUDIO_BROWSER_HEADLESS") == "1",
                                  pace=float(os.environ.get("RESUME_STUDIO_BROWSER_PACE") or 1))
    inst.url["url"] = ""
    inst.focus["fn"] = lambda: webbrowser.open(inst.url["url"]) if inst.url["url"] else None
    _load(inst, inst.app, data_path, watch_interval)
    return inst


def _ports(url: str | None) -> set[int]:
    """The window's own port (the hosted web interface only accepts frames from it)."""
    try:
        port = urlparse(url or "").port
    except ValueError:
        return set()
    return {port} if port else set()


def switch_data(inst: Instance, path: str | Path, prepare: Callable[[], Any] | None = None) -> Any:
    """Work on another data file from now on, in the same window and on the same port: a fresh
    app (studio, chats, watcher) for it, and the bound one hands it every request.
    Chats and history live next to each data file, so they switch along. `prepare` runs while
    nothing has the old data open (moving it); if it fails, the old file is loaded again."""
    old_studio, interval = inst.studio, inst.watcher.interval
    app = App(static_dir=WEB)
    inst.stop()
    try:
        done = prepare() if prepare else None
    except Exception:
        _load(inst, app, old_studio.store.path, interval)
        inst.app.forward = app
        raise
    _load(inst, app, path, interval)
    inst.app.forward = app
    fn = inst.switched.get("fn")
    if fn:
        fn(old_studio, inst.studio)
    return done


def _load(inst: Instance, app: App, data_path: str | Path, watch_interval: float) -> None:
    """Point `inst` at `data_path` and register every route on `app`. Routes reach the window
    (focus, pickers) and the switch through `inst`, which outlives any one data file."""
    studio = Studio(data_path)
    studio.ensure_file()
    # the installed fonts are part of the first page of state: read while the window loads, asked anew once it is up
    def look_for_fonts() -> None:
        fonts.catalog()
        if inst.window:
            startgate.wait()
            fonts.refresh()

    threading.Thread(target=look_for_fonts, name="fonts", daemon=True).start()
    # what each installed agent offers (models, effort, modes, account): cached, refreshed at every start
    hub = AgentHub(studio.data_dir, studio.store.cache_dir)
    chats = ChatRunner(app.bus, ChatStore(studio.store.state_dir / "chats"), cwd=studio.data_dir, hub=hub)
    chats.naming_dir = studio.store.cache_dir / "naming"
    # the app's own code is read-only to every chat; what inside its folder is data stays writable
    local = inst.prefs.path.parent if inst.prefs else places.local_home()
    chats.guard = CodeGuard(ROOT, lambda: [studio.store.state_dir, studio.store.path, studio.store.cache_dir,
                                           local, ROOT / ".local", ROOT / ".cache",
                                           # the data's own folder (<skill>/data): exports and the rest beside the file
                                           *([studio.data_dir] if studio.data_dir != ROOT else [])])
    tracker = EvidenceTracker(studio.store.state_dir)
    for agent_id, info in hub.infos.items():
        if agent_id == "claude" or info.agent.installed():
            info.refresh_async(lambda a=agent_id: app.bus.publish("claude.info", {"agent": a}))
    api.register(app, studio, chats, tracker, hub, prefs=inst.prefs)
    turncheck.watch(studio, chats)   # a reply that broke the data file is sent back to fix it
    identity ={"app": "resume-studio", "data": str(studio.store.path)}
    inst.studio, inst.chats, inst.identity, inst.agents = studio, chats, identity, hub
    window = inst.window

    app.route("GET", "/api/instance")(lambda req: {**identity, "window": window})

    # ---- interface language: the computer's, unless the user picked one ----
    prefs = inst.prefs
    assert prefs is not None
    i18n.set_lang(prefs.ui_lang())

    @app.route("POST", "/api/data-file")
    def data_file(req):
        """Open another data file ({"mode": "open"}), start a new one ({"mode": "new"}) or move all
        the data to another folder ({"mode": "move"}), picked in the native dialog. Remembered as
        this computer's choice for the next start."""
        mode = (req.json() or {}).get("mode")
        if mode not in ("open", "new", "move"):
            raise HttpError(400, "mode must be open, new or move")
        if mode == "move":
            return move_data()
        try:
            picked = dialogs.pick("yaml" if mode == "open" else "save", str(studio.data_dir), inst.dialog.get("fn"))
        except Exception as e:  # noqa: BLE001
            raise HttpError(500, i18n.t("Can't open the file picker: {error}", error=e))
        if not picked:
            return {"path": None}
        target = Path(picked[0]).expanduser().resolve()
        if mode == "new" and target.suffix.lower() not in (".yaml", ".yml"):
            target = target.with_suffix(".yaml")
        if target == studio.store.path.resolve():
            return {"path": str(target), "same": True}
        existed = target.exists()     # "new" on an existing file opens it; it is never overwritten
        if mode == "open" and not existed:
            raise HttpError(404, i18n.t("File not found: {path}", path=target))
        if existed:
            try:
                Studio(target).probe()
            except Exception as e:  # noqa: BLE001
                raise HttpError(400, i18n.t("This file can't be read as a resume: {error}", error=e))
        probe = Studio(target)   # one window per data file: two would overwrite each other's edits
        if running_instance(probe.store.cache_dir / "server.json", {"app": "resume-studio", "data": str(probe.store.path)}):
            raise HttpError(409, i18n.t("This file is already open in another Resume Studio window."))
        switch_data(inst, target)
        prefs.save(data=str(target), data_settled=True)
        return {"path": str(target), "created": not existed}

    def move_data() -> dict:
        try:
            picked = dialogs.pick("folder", str(studio.data_dir.parent), inst.dialog.get("fn"))
        except Exception as e:  # noqa: BLE001
            raise HttpError(500, i18n.t("Can't open the file picker: {error}", error=e))
        if not picked:
            return {"path": None}
        folder = Path(picked[0]).expanduser().resolve()
        try:
            datafolder.check_move(studio, folder)
        except ValueError as e:
            raise HttpError(409, str(e))
        target = folder / studio.store.path.name
        try:
            target, left = switch_data(inst, target, lambda: datafolder.move_to(studio, folder))
        except (OSError, ValueError) as e:
            raise HttpError(500, i18n.t("Couldn't move your data: {error}", error=e))
        prefs.save(data=str(target), data_settled=True)
        return {"path": str(target), "moved": True, "left": left}

    @app.route("GET", "/api/storage")
    def storage_list(req):
        """Settings → Data: everything kept of the user's, where and how much (resume/storage.py)."""
        return storage.overview(studio, chats.store.list(), prefs.path.parent)

    @app.route("POST", "/api/storage-reveal")
    def storage_reveal(req):
        """Open one of the folders of that list in the file manager: {"part": "data" | "local" | an agent's id}."""
        part = (req.json() or {}).get("part")
        see = storage.overview(studio, chats.store.list(), prefs.path.parent) if part not in ("data", "local") else {}
        folder = {"data": str(studio.data_dir), "local": str(prefs.path.parent)}.get(part) or next(
            (a["folder"] for a in see.get("agents", []) if a["id"] == part), None)
        if not folder or not Path(folder).is_dir():
            raise HttpError(404, i18n.t("File not found: {path}", path=folder or ""))
        if os.name == "nt" and not os.environ.get("STUDIO_NO_SHELL"):
            os.startfile(folder)
        return {"ok": True, "folder": folder}

    @app.route("POST", "/api/storage-move")
    def storage_move(req):
        """This computer's part to another folder: noted now, done by the next start, while no window holds its files
        (scripts/studio.py settle). {"cancel": true} takes the note back."""
        if os.environ.get("RESUME_STUDIO_PREFS"):
            raise HttpError(409, i18n.t("This location is set by the environment variable RESUME_STUDIO_PREFS."))
        if (req.json() or {}).get("cancel"):
            places.point(next=None)
            return {"next": None}
        try:
            picked = dialogs.pick("folder", str(prefs.path.parent.parent), inst.dialog.get("fn"))
        except Exception as e:  # noqa: BLE001
            raise HttpError(500, i18n.t("Can't open the file picker: {error}", error=e))
        if not picked:
            return {"next": places.pointer().get("next")}
        try:
            goal = storage.local_goal(Path(picked[0]).expanduser().resolve(), prefs.path.parent)
        except ValueError as e:
            raise HttpError(409, str(e))
        places.point(next=str(goal))
        return {"next": str(goal)}

    @app.route("POST", "/api/data-export")
    def data_export(req):
        """Everything of this data file as one zip, saved where the user picks."""
        name = f"resume-studio-{time.strftime('%Y%m%d')}.zip"
        try:
            picked = dialogs.pick("zip", str(Path.home() / "Downloads"), inst.dialog.get("fn"), name)
        except Exception as e:  # noqa: BLE001
            raise HttpError(500, i18n.t("Can't open the file picker: {error}", error=e))
        if not picked:
            return {"path": None}
        target = Path(picked[0]).expanduser().resolve()
        if target.suffix.lower() != ".zip":
            target = target.with_name(target.name + ".zip")
        try:
            n = datafolder.export_zip(studio, target)
        except OSError as e:
            raise HttpError(500, i18n.t("Couldn't export your data: {error}", error=e))
        return {"path": str(target), "files": n}

    @app.route("GET", "/i18n.js")
    def i18n_js(req):
        """Loaded before the page's scripts, so every string they build is already translated."""
        lang = i18n.current()
        data = {"lang": lang, "dict": i18n.catalog(lang), "chosen": prefs.load().get("ui_lang"),
                "system": i18n.system_lang(), "langs": i18n.UI_LANGS}
        return TextResponse("window.I18N = " + json.dumps(data, ensure_ascii=False) + ";\n", "application/javascript")

    @app.route("GET", "/window.js")
    def window_js(req):
        """Loaded in the page's <head>: in the window with its own title bar, the header keeps room on its
        right for the minimize / maximize / close buttons before anything is drawn."""
        on = bool(inst.titlebar.get("on"))
        if inst.asked.get("fn"):
            inst.asked["fn"]("page asked for")
        return TextResponse("document.documentElement.classList.toggle('own-titlebar', %s);\nwindow.LOOK = %s;\n"
                            % ("true" if on else "false", json.dumps(looks())), "application/javascript")

    def looks() -> dict:
        """The style, light or dark, and the text size (Settings → Appearance); what the file has wrong is the default."""
        kept = prefs.load()
        return {k: kept[k] if kept.get(k) in allowed else allowed[0] for k, allowed in LOOKS.items()}

    @app.route("PUT", "/api/prefs")
    def set_prefs(req):
        """ui_lang: a language code, or null to follow the computer again (the page reloads after).
        ai_new_chat: whether a button that asks the AI starts a new chat (true when never set)."""
        b = req.json() or {}
        if "ui_lang" in b:
            prefs.save(ui_lang=b["ui_lang"] if b["ui_lang"] in i18n.UI_LANGS else None)   # None drops the choice
            i18n.set_lang(prefs.ui_lang())
        if "ai_new_chat" in b:
            prefs.save(ai_new_chat=bool(b["ai_new_chat"]))
        picked = {k: b[k] for k in LOOKS if k in b}
        if any(v not in LOOKS[k] for k, v in picked.items()):
            raise HttpError(400, "unknown look")
        if picked:
            prefs.save(**picked)
        return {"ui_lang": i18n.current(), "chosen": prefs.load().get("ui_lang"), **looks(),
                "ai_new_chat": prefs.load().get("ai_new_chat") is not False}

    @app.route("POST", "/api/window-colors")
    def window_colors(req):
        """The window's own buttons are painted by Windows' side of it (native/TitleBar.cs): in the header's colours,
        whichever style the page wears. `bg` and `fg` are 0xRRGGBB. In a browser there are none to paint."""
        b = req.json() or {}
        fn: Callable | None = inst.titlebar.get("colors")
        if fn and all(isinstance(b.get(k), int) and 0 <= b[k] <= 0xFFFFFF for k in ("bg", "fg")):
            fn(b["bg"], b["fg"])
            return {"ok": True}
        return {"ok": False}

    @app.route("POST", "/api/focus")
    def focus(req):
        fn: Callable | None = inst.focus.get("fn")
        if fn:
            fn()
        return {"ok": True}

    @app.route("POST", "/api/yield")
    def give_way(req):
        """Resume Studio.exe always opens its own window (2026-11-14): one served to a browser on the same data
        file (a dev server, a tab the user opened) stops and leaves the data file to it. A window never yields."""
        if window:
            return {"ok": False}
        app.stop_soon()
        return {"ok": True}

    @app.route("POST", "/api/drawn")
    def drawn(req):
        """The page has drawn its first screen. The window starts hidden and shows now, so it never opens as an
        empty frame (scripts/studio.py); in the browser it's nothing. Answered once the window is on screen: the
        page holds its heavier loads until then (they kept the window from drawing its title bar)."""
        fn: Callable | None = inst.ready.get("fn")
        if fn:
            fn()
        startgate.release()
        return {"ok": bool(fn)}

    @app.route("POST", "/api/attention")
    def attention(req):
        """A reply ended or waits for the user while the window is in the background: its taskbar button flashes."""
        fn: Callable | None = inst.attention.get("fn")
        if fn:
            fn()
        return {"ok": bool(fn)}

    @app.route("POST", "/api/reveal")
    def reveal(req):
        """Open a folder in Explorer — only inside the data folder or the export folder ({exports: true}: that one)."""
        b = req.json() or {}
        out = studio.export_dir().resolve()
        target = (out if b.get("exports") else Path(str(b.get("path") or ""))).resolve()
        if not any(target.is_relative_to(d) for d in (studio.data_dir.resolve(), out)):
            return {"ok": False}
        if not target.exists():
            return {"ok": False}
        if os.name == "nt" and not os.environ.get("STUDIO_NO_SHELL"):
            os.startfile(str(target if target.is_dir() else target.parent))
        return {"ok": True}

    @app.route("POST", "/api/pick")
    def pick(req):
        """Native folder / file picker. The page cannot see real paths, so the server asks."""
        b = req.json() or {}
        kind = "files" if b.get("kind") == "files" else "folder"
        try:
            paths = dialogs.pick(kind, b.get("initial"), inst.dialog.get("fn"))
        except Exception as e:  # noqa: BLE001
            raise HttpError(500, i18n.t("Can't open the file picker: {error}", error=e))
        return {"paths": paths}

    @app.route("GET", "/api/clipboard")
    def clipboard(req):
        """For the page's own right-click menu: WebView2's clipboard read needs a permission prompt."""
        try:
            return {"text": dialogs.read_clipboard()}
        except Exception:  # noqa: BLE001
            return {"text": ""}

    @app.route("POST", "/api/reveal-any")
    def reveal_any(req):
        """Open one of the entry's evidence paths in Explorer (paths the user picked themselves)."""
        target = Path(str(req.json().get("path") or "")).expanduser()
        doc, _ = studio.store.load()
        known = {str(p) for e in doc.get("entries") or [] for p in e.get("evidence") or []}
        known |= {str(p) for p in (doc.get("settings") or {}).get("project_roots") or []}
        if str(req.json().get("path")) not in known or not target.exists():
            return {"ok": False}
        if os.name == "nt" and not os.environ.get("STUDIO_NO_SHELL"):
            os.startfile(str(target if target.is_dir() else target.parent))
        return {"ok": True}

    @app.route("POST", "/api/open")
    def open_url(req):
        url = str(req.json().get("url") or "")
        if url.startswith(("http://", "https://")) and not os.environ.get("STUDIO_NO_SHELL"):
            webbrowser.open(url)
        return {"ok": True}

    # a change the window didn't write (an AI's edit) keeps the text before it in history, as a save does
    inst.watcher = FileWatcher(studio.store.path, studio.store.digest_text,
                               lambda digest: app.bus.publish("file", {"digest": digest}), interval=watch_interval,
                               before=studio.store.keep_outside)
    inst.watcher.start()

    # ---- the job-posting tool: chats in its folder, its tracker and reports in the Applications tab ----
    tool = inst.jobtool
    assert tool is not None
    refresh_ws = lambda: jobs_api.workspace_for(tool, studio, chats, career_ops.TOOLS, tool.env())  # noqa: E731
    refresh_ws()
    web = inst.web
    if web is not None:
        web.on_change = lambda: app.bus.publish("jobs.web", {})
    jobs_api.register(app, studio, chats, tool, pick_folder=jobs_api.folder_picker(inst), refresh_workspace=refresh_ws,
                      web=web)
    inst.jobs_watcher = SignatureWatcher(tool.signature, lambda: app.bus.publish("jobs", {}),
                                         interval=max(watch_interval * 3, 1.0))
    inst.jobs_watcher.start()

    # ---- autofill: online profiles kept in step with a resume subset, in the browser ----
    assert inst.browser is not None
    fill = autofill_api.register(app, studio, chats, inst.browser)

    # ---- the job hunt: applications, companies and platforms (Resume Studio's own tracker) ----
    # its Platforms are the sites that are platforms; a company's 网申 profile is on the company's page
    inst.hunt = hunt_api.register(app, studio, tool, prefs, platforms=lambda: [s for s in fill.summary() if s["kind"] != "company"],
                                  browser=inst.browser)
    hunt_store = inst.hunt
    fill.companies = lambda: {c["id"]: c for c in hunt_store.companies()}
    fill.logo_url = hunt_store.platform_logo_url
    fill.want_logos = hunt_store.want_platform_logos
    hunt_store.want_platform_logos(wait=True)   # the platforms already on the list
    inst.fill = fill

    # ---- the plan: one document Claude helps the user write, with its versions (docs/PLAN.md) ----
    inst.plan, inst.plan_watcher = plan_api.register(app, studio, chats, watch_interval=watch_interval)

    # ---- interview preparation: a question bank per application, and the entries' own questions (docs/INTERVIEW.md) ----
    studio.interviews, inst.interview_watcher = interview_api.register(app, studio, chats, inst.hunt, watch_interval=watch_interval)
    studio.interview_info = lambda iv: interview_api.app_info(inst.hunt, iv.get("app") or "")

    # ---- plugins: other kinds of applying, described as data, and the plugin market (docs/PLUGINS.md) ----
    # installed from the market: per computer, next to the app's own preferences (git-ignored)
    inst.plugins, inst.plugins_watcher = plugins_api.register(app, studio, chats, prefs, prefs.path.parent / "plugins",
                                                              watch_interval=watch_interval)
