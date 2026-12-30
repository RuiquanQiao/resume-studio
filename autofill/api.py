"""HTTP routes for the Autofill workspace and for scripts/browser.py (the command Claude drives the
browser with). The browser belongs to the computer (one per Resume Studio window); the plan and
what was read belong to the data file."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from core import agents
from core.browser import BrowserError, ManagedBrowser, UserHasControl
from core.chat import ChatRunner, Workspace, valid_effort, valid_mode, valid_model
from core.handoff import Control
from core.i18n import t
from core.server import App, FileResponse, HttpError, Request
from jobhunt import prompts as hunt_prompts
from resume import model
from resume import prompts as rp
from resume.service import Studio

from . import autologin, profile, prompts, recipe, route, signin
from . import sites as sites_mod
from . import facts as facts_mod
from . import materials as materials_mod
from .service import Autofill
from .sites import Site

KIND = "autofill"   # the chat workspace this tab's chats had before the chat was one (old chats still name it)


def register(app: App, studio: Studio, chats: ChatRunner, browser: ManagedBrowser) -> Autofill:
    fill = Autofill(studio)
    shots = studio.store.cache_dir / "browser"

    def publish(site_id: str | None = None) -> None:
        app.bus.publish("autofill", {"site": site_id})

    # a site's page shows whether its read is running: any reply in a site's chat moves it, not only the one a
    # button started (a second message in 国聘's read chat left "the AI is reading" on after it ended, 2026-11-15)
    def chat_turned(chat_id: str, running: bool) -> None:
        site = (chats.store.meta(chat_id) or {}).get("site")
        if site:
            publish(str(site))
    chats.on_turn.append(chat_turned)

    browser.on_change = lambda: app.bus.publish("browser", browser.status())
    browser.busy = lambda: bool(chats.running())   # Claude may use it at any point of a reply: it waits for the end
    browser.active = chats.busy                    # a replying chat keeps its tab: no other work takes it meanwhile

    def body(req: Request) -> dict:
        data = req.json()
        if not isinstance(data, dict):
            raise HttpError(400, "body must be a JSON object")
        return data

    def site_of(req: Request) -> Site:
        s = fill.site(req.params["site"])
        if s is None:
            raise HttpError(404, t("Unknown site: {name}", name=req.params["site"]))
        return s

    def bro(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except (BrowserError, UserHasControl) as e:
            raise HttpError(409, str(e))

    # ---- who drives the chat's tab: the AI, or the user (core/handoff.py) -----------------------------
    hand = browser.handoff
    hand.cli = prompts.cli(str(studio.store.path))
    checks = signin.Checks(fill.root)
    judge = signin.Judge(browser, checks)   # is the user signed in: the address, the site's own check, the page
    logins = autologin.Recipes(fill.root)   # how to sign in again with the password the browser saved

    def control_changed(key: str | None, c: Control) -> None:
        """The chat says it too, under "Working…": the tab is the user's, with the way to hand it back."""
        turn = chats.turns.get(key or "")
        if turn is None:
            return
        if c.mode == "user":
            chats.wait_status(key, t("You have taken over the browser. The AI is paused until you hand it back."), "control", {})
        elif c.mode == "ai" and turn.status_kind == "control":
            chats.wait_status(key, None)
    hand.on_change = control_changed

    def stop_work(key: str) -> None:
        if chats.store.meta(key):
            chats.cancel(key)
    hand.on_stop = stop_work
    hand.stoppable = lambda key: bool(chats.store.meta(key))

    # a reply that ended holds no tab: the next one starts with the AI driving (and the bar gone)
    chats.on_turn.append(lambda chat_id, running: None if running else hand.release(chat_id))
    # a reply that worked in the user's own page of a site (they had it open) leaves that page theirs again, where the
    # AI left it: what it did there stays in sight
    chats.on_turn.append(lambda chat_id, running: None if running else browser.give_back(chat_id, restore=False))

    def settings_of(b: dict) -> dict:
        out = {}
        if b.get("model") is not None and valid_model(b["model"]):
            out["model_choice"] = b["model"] or None
        if b.get("effort") is not None and valid_effort(b["effort"], b.get("agent")):
            out["effort"] = b["effort"] or None
        if b.get("mode") is not None and valid_mode(b["mode"], b.get("agent")):
            out["mode"] = b["mode"] or None
        if b.get("agent") and agents.valid(b["agent"]):
            out["agent"] = b["agent"]
        return out

    def note() -> str:
        doc, _ = studio.store.load()
        roots = [str(p) for p in (doc.get("settings") or {}).get("project_roots") or []]
        return rp.ui_context(str(studio.store.path), None, None, roots)

    # every chat in the data folder, whichever workspace it was started in, knows the tracker's and the
    # browser's commands (docs/LAYOUT.md: one chat)
    chats.notes.append(lambda: hunt_prompts.tools_note(str(studio.store.path)) + "\n" + prompts.tools_note(str(studio.store.path)))
    # chats started here before the chat was one: they run in the data folder like any other
    chats.workspaces[KIND] = Workspace(KIND, studio.data_dir, label="Applying")

    def start_chat(b: dict, site: Site | None, title: str, text: str = "", procedure: str = "",
                   on_done: Callable[[bool], None] | None = None, action: str = "") -> dict:
        chat = chats.store.create(title=title[:60], site=site.id if site else None, **settings_of(b))
        if text:
            try:
                # the procedure goes to Claude with the message (so a later "go on" still has it); the chat shows the message
                chats.send(chat["id"], text + ("\n\n" + procedure if procedure else ""), shown=text, context=note(),
                           meta={"action": action or None, "site": site.id if site else None}, on_done=on_done)
            except RuntimeError as e:
                chats.store.delete(chat["id"])
                raise HttpError(409, str(e))
        return chats.store.meta(chat["id"]) or chat

    # ---- the workspace -----------------------------------------------------------------
    @app.route("GET", "/api/autofill")
    def overview(req: Request):
        return {"browser": browser.status(), "sites": fill.summary(), "presets": fill.presets()}

    def site_fields(b: dict) -> dict:
        out = {}
        for k in ("name", "home", "lang", "notes"):
            if b.get(k) is not None:
                if not isinstance(b[k], str):
                    raise HttpError(400, f"{k} must be text")
                out[k] = b[k]
        lang = out.get("lang")
        if lang:
            doc, _ = studio.store.load()
            if lang not in [str(x) for x in (doc.get("settings") or {}).get("languages") or []]:
                raise HttpError(400, t("{lang} isn't one of this file's resume languages", lang=lang))
        return out

    def bad_home(e: ValueError) -> HttpError:
        if str(e) == "home":
            return HttpError(400, t("The address must be a web address, like https://www.example.com/profile"))
        return HttpError(400, str(e))

    @app.route("POST", "/api/autofill/sites")
    def add_site(req: Request):
        """A site on the list: one Resume Studio knows (`preset`), or any other by its address."""
        b = body(req)
        try:
            if b.get("company"):
                # a company's 网申 profile: its name and address are the company's
                site = fill.add_company_site(str(b["company"]))
            else:
                site = fill.add_site(preset=str(b.get("preset") or ""), **site_fields(b))
        except KeyError:
            raise HttpError(404, t("Unknown company: {name}", name=str(b.get("company"))))
        except ValueError as e:
            if str(e) == "company-site":
                raise HttpError(400, t("First give the address where you sign up on its careers site."))
            raise bad_home(e)
        publish(site.id)
        fill.want_logos()
        return {"site": site.public(), "sites": fill.summary(), "presets": fill.presets()}

    @app.route("PUT", "/api/autofill/{site}/settings")
    def edit_site(req: Request):
        site, b = site_of(req), body(req)
        try:
            fill.edit_site(site.id, **site_fields(b))
            if b.get("index") is not None:
                fill.move_site(site.id, int(b["index"]))
        except ValueError as e:
            raise bad_home(e)
        publish(site.id)
        fill.want_logos()   # a new address: the logo follows it
        return {"sites": fill.summary(), "presets": fill.presets()}

    @app.route("DELETE", "/api/autofill/{site}")
    def remove_site(req: Request):
        fill.remove_site(site_of(req).id)
        publish(None)
        return {"sites": fill.summary(), "presets": fill.presets()}

    def full(site: Site) -> dict:
        v = fill.view(site)
        return {**v, "reading": bool(v["read_chat"]) and chats.busy(v["read_chat"]), "browser": browser.status(),
                "pushing": bool(pushing.get(site.id))}   # recipes replaying now (no AI)

    @app.route("GET", "/api/autofill/{site}")
    def site_view(req: Request):
        return full(site_of(req))

    @app.route("PUT", "/api/autofill/{site}")
    def choose(req: Request):
        """Which resume subset and language the copy is compared with, and the ticks on the changes to push."""
        site, b = site_of(req), body(req)
        doc, _ = studio.store.load()
        vid = b.get("subset_id")
        if vid is not None and model.get_subset(doc, str(vid)) is None:
            raise HttpError(404, t("Subset {id} doesn't exist", id=vid))
        lang = b.get("lang")
        langs = [str(x) for x in (doc.get("settings") or {}).get("languages") or []]
        if lang is not None and str(lang) not in langs:
            raise HttpError(400, t("{lang} isn't one of this file's resume languages", lang=lang))
        ticks = b.get("ticks")
        if ticks is not None and not isinstance(ticks, dict):
            raise HttpError(400, "ticks must be an object")
        fill.choose(site, subset_id=str(vid) if vid is not None else None, lang=str(lang) if lang is not None else None,
                    ticks=ticks)
        if vid is not None or lang is not None:   # ticks come from this window only: no echo
            publish(site.id)
        return full(site)

    @app.route("PUT", "/api/autofill/{site}/local")
    def edit_local(req: Request):
        """One edit to the local copy (autofill/service.py `edit`)."""
        site, b = site_of(req), body(req)
        try:
            out = fill.edit(site, b)
        except KeyError as e:
            raise HttpError(404, f"no such item or conflict: {e}")
        except ValueError as e:
            raise HttpError(400, str(e))
        if b.get("op") != "set":   # typing comes from this window: no echo while the user types
            publish(site.id)
        return {**full(site), **out}

    @app.route("POST", "/api/autofill/{site}/open")
    def open_site(req: Request):
        """Show the site in the browser (the user signs in there, or looks)."""
        site = site_of(req)
        st = fill.load(site.id)
        url = site.open_url(str((st.get("current") or {}).get("url") or ""))
        if site.plain_window:
            # a site whose security check refuses a controlled browser: a plain window on the same profile (signed in
            # as before), for the user to look around in; the window's own work closes it first (leave_browse)
            bro(lambda: browser.sign_in(url, purpose="browse"))
            return {"url": browser.signin_url, "signed_out": bool(st.get("signed_out")), "browser": browser.status()}
        bro(lambda: browser.ensure(window=True))           # opened where the user sees it, not first without a window
        here = bro(lambda: browser.open(url))
        bro(browser.front)
        browser.claim()                                    # the user's now: it stays until they close it
        said, _ = judge(site, str(here.get("url") or ""))
        if said is not None:                               # no answer (no check, an ordinary address): as it was
            fill.save(site.id, signed_out=not said)
        out = bool(fill.load(site.id).get("signed_out"))
        publish(site.id)
        if needs_reading(site) or waits_sign_in(site):
            watch_sign_in(site)
        return {**here, "signed_out": out, "browser": browser.status()}

    def needs_reading(site: Site) -> bool:
        """The site's page asks the user to do something before it reads again: sign in, or a read that failed with
        no way to tell whether the sign-in expired. Not a route the site's own check says is broken while signed in."""
        st = fill.load(site.id)
        if not st.get("route"):
            return False
        return bool(st.get("signed_out")) or (bool(st.get("route_broken"))
                                              and (st.get("last_check") or {}).get("sign_in") != "in")

    def waits_sign_in(site: Site) -> bool:
        """A site with no route yet (its first read stopped at the sign-in) that still says to sign in: nothing can be
        read again by itself, so seeing the user signed in is all there is to do (2026-12-17: signed in, and
        the bar stayed, because only a site with a route was watched)."""
        st = fill.load(site.id)
        return not st.get("route") and bool(st.get("signed_out"))

    watching: dict[str, bool] = {}

    def watch_sign_in(site: Site) -> None:
        """The user opened the site to sign in ("Sign in to …"): the window sees by itself when they are, and reads the
        site again by the route (no AI, seconds), so the yellow bar goes once the read works; no "I've signed in" to
        press, and nothing at all when they were signed in already (国聘, 2026-11-16: the bar stayed although the
        site had them signed in). Signed in means the site's sign-in check says so when one is recorded, else a page
        of the site with no sign of a sign-in on it (no sign-in address, password field or lone "登录" button); then
        the read itself is the test, tried again while it fails."""
        if watching.get(site.id):
            return
        watching[site.id] = True

        def run() -> None:
            end = time.monotonic() + 15 * 60
            tried_at, tried_url = 0.0, ""
            asked_at, asked_url = 0.0, ""
            # it only looks: a browser closed meanwhile (by the user, or the app quitting) stays closed
            browser.local.look_only = True
            try:
                while time.monotonic() < end and browser.state == "running" and (needs_reading(site) or waits_sign_in(site)):
                    if tried_at or asked_at:
                        time.sleep(3)
                    try:
                        with browser.acting(None), hand.exempt():   # a read-only look, never the user's input
                            url = str(bro(browser.here).get("url") or "")
                            if not site.owns(url):
                                continue
                            # the site's own check is a call to the site: made when the page changed, else every 30 s
                            # at most, never every 3 s (each call a visit; wecruit renews its session at each one)
                            ask = url != asked_url or time.monotonic() - asked_at > 30
                            if ask:
                                asked_at, asked_url = time.monotonic(), url
                            said, _ = judge(site, url, deep=not checks.find(url, site), ask=ask)
                    except (HttpError, BrowserError, UserHasControl):
                        continue
                    if said is False:
                        continue
                    if waits_sign_in(site):   # no route to read by: a page of the site with no sign-in on it is enough
                        signed_in_now(site)
                        break
                    if said is True:
                        signed_in_now(site)   # the bar goes now; the read waits for the user below
                    # the read waits until the user has left the site: reading it beside them, a moment after they
                    # signed in, signed them out of a HotJob site at their next click (2026-12-18). The window's Check for
                    # updates still reads at once, in their own page
                    if browser.user_tab_on(url):
                        while browser.state == "running" and browser.user_tab_on(url):
                            time.sleep(3)
                        if browser.state != "running":
                            break
                    # signed in (by the check), or no sign against it: read. Without a check, a read that failed is
                    # tried again when the page changes, else after a while (the user may still be signing in)
                    if said is None and tried_at and url == tried_url and time.monotonic() - tried_at < 20:
                        continue
                    tried_at, tried_url = time.monotonic(), url
                    if checking.get(site.id):
                        continue
                    try:
                        start_check(site, wait=True)
                    except HttpError:
                        pass
                    if said is True:
                        break   # signed in by the check: read once, whatever it found
            finally:
                watching.pop(site.id, None)
        threading.Thread(target=run, daemon=True, name=f"autofill-signin-{site.id}").start()

    # ---- check for updates: by the recorded route (no Claude), or Claude reads and records it ----
    checking: dict[str, bool] = {}

    def run_check(site: Site) -> dict:
        st = fill.load(site.id)
        r = st.get("route")
        base, _ = fill.copies(site.id, st)

        def progress(n: int, total: int, url: str) -> None:
            fill.save(site.id, checking={"page": n + 1, "pages": total, "url": url})
            publish(site.id)

        try:
            with browser.hold(), browser.acting(f"check:{site.id}"):
                bro(browser.ensure)
                try:
                    reading, scope = route.run(browser, site, r, base, progress, judge=judge)
                except route.RouteBroken as e:
                    # signed out: the site's sign-in recipe signs in again by itself (国聘's sign-in lasts 8 hours),
                    # then the route reads once more; only when it can't is the user asked
                    if not (e.signed_out and signed_in_by_recipe(site)):
                        raise
                    reading, scope = route.run(browser, site, r, base, progress, judge=judge)
            return {"ok": True, **fill.take_reading(site, reading, scope, "route")}
        except route.RouteBroken as e:
            fill.check_failed(site, str(e), e.signed_out, e.sign_in)
            return {"ok": False, "error": str(e), "page": e.page, "signed_out": e.signed_out, "sign_in": e.sign_in}
        except UserHasControl as e:
            # the tab is the user's (signing in, or taken over): the check waits for them, nothing failed. Its text
            # is the AI's instruction (what to run), so it goes to the AI only, never into what the window shows
            fill.save(site.id, checking=None)
            return {"ok": False, "paused": e.mode, "error": str(e)}
        except (BrowserError, HttpError) as e:
            fill.check_failed(site, str(e))
            return {"ok": False, "error": str(e)}
        finally:
            # read in the user's own page because they had the site open (never a second tab there): that page
            # opens again where they were
            browser.give_back(f"check:{site.id}")
            checking.pop(site.id, None)
            publish(site.id)

    def start_check(site: Site, wait: bool = False) -> dict:
        if checking.get(site.id):
            raise HttpError(409, t("Resume Studio is already checking {site}", site=site.name))
        checking[site.id] = True
        fill.save(site.id, checking={"page": 0, "pages": len(fill.load(site.id)["route"]["pages"]), "url": ""})
        publish(site.id)
        if wait:
            return run_check(site)
        threading.Thread(target=run_check, args=(site,), daemon=True, name=f"autofill-check-{site.id}").start()
        return {"started": True}

    starting: set[str] = set()   # sites whose read or push is being started
    start_lock = threading.Lock()

    @contextmanager
    def start_once(site: Site, busy: str):
        """The browser takes seconds to start: a second press in that time (a double click, another window) started a
        second chat with the same work, two agents in one live profile."""
        with start_lock:
            if site.id in starting:
                raise HttpError(409, busy)
            starting.add(site.id)
        try:
            yield
        finally:
            starting.discard(site.id)

    def learn_chat(site: Site, b: dict, repair: str = "") -> dict:
        busy = t("Resume Studio is already checking {site}", site=site.name)
        with start_once(site, busy):
            st = fill.load(site.id)
            if st.get("read_chat") and chats.busy(st["read_chat"]):
                raise HttpError(409, busy)
            return start_learning(site, b, repair, st)

    def start_learning(site: Site, b: dict, repair: str, st: dict) -> dict:
        bro(browser.ensure)

        def done(ok: bool) -> None:
            publish(site.id)

        base, _ = fill.copies(site.id, st)
        chat = start_chat(b, site, t("Read {site}", site=site.name), prompts.learn_message(site, bool(st.get("route")), repair),
                          prompts.learn_context(site, str(studio.store.path), st.get("route"), repair, base is not None),
                          done, action="autofill_read")
        fill.save(site.id, read_chat=chat["id"])
        publish(site.id)
        return chat

    @app.route("POST", "/api/autofill/{site}/check")
    def check(req: Request):
        """Check for updates: the route reads the site when one is recorded, else Claude reads it and records one."""
        site, b = site_of(req), body(req)
        bro(browser.leave_browse)   # the user asked for it: a window opened only to look around closes first
        if fill.load(site.id).get("route"):
            return {"mode": "route", **start_check(site, wait=bool(b.get("wait")))}
        return {"mode": "claude", "chat": learn_chat(site, b)}

    @app.route("POST", "/api/autofill/{site}/learn")
    def learn(req: Request):
        """Claude reads the site and records the route anew (first time, or after the site changed)."""
        site, b = site_of(req), body(req)
        bro(browser.leave_browse)
        return {"mode": "claude", "chat": learn_chat(site, b, str(fill.load(site.id).get("route_broken") or ""))}

    # ---- the applicant details (个人信息): one answer per field, for every site --------------------------------
    facts = fill.facts
    materials = materials_mod.Materials(studio.store.state_dir)
    facts.on_change = lambda: app.bus.publish("facts", {})

    def facts_view() -> dict:
        cs = fill._companies()
        return {"fields": facts.fields(), "relatives": facts.relatives(), "by_company": facts.by_company(),
                "groups": [{"id": k, "name": v} for k, v in facts_mod.GROUPS.items()],
                "derived": [{"id": k, "name": v} for k, v in facts_mod.DERIVED_NAMES.items()],
                "companies": sorted(({"id": k, "name": str(c.get("name") or k)} for k, c in cs.items()), key=lambda c: c["name"])}

    def facts_changed() -> None:
        app.bus.publish("facts", {})
        publish(None)   # what waits to go up on each site follows the answers

    def facts_call(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except KeyError as e:
            raise HttpError(404, t("Unknown field: {name}", name=str(e).strip("'\"")))
        except ValueError as e:
            raise HttpError(400, str(e))

    @app.route("GET", "/api/facts")
    def facts_get(req: Request):
        return facts_view()

    @app.route("POST", "/api/facts")
    def facts_add(req: Request):
        """A field of the user's own (a question no site asked yet)."""
        b = body(req)
        name = str(b.get("name") or "").strip()
        if not name:
            raise HttpError(400, t("A field needs a name"))
        with facts.lock:   # two adds at once: the second is told in the window's language, like any other
            if facts.find(name) is not None or facts.derived(name) or facts.is_relatives(name):
                raise HttpError(409, t("“{name}” is already a field", name=name))
            f = facts_call(lambda: facts.add(name, kind=str(b.get("kind") or ""), options=b.get("options") or None,
                                             sensitive=bool(b.get("sensitive")), group=str(b.get("group") or "")))
        facts_changed()
        return {**facts_view(), "id": (f or {}).get("id")}

    @app.route("PUT", "/api/facts/{fid}")
    def facts_set(req: Request):
        b = body(req)
        facts_call(lambda: facts.set(req.params["fid"], value=b.get("value"), name=b.get("name"), alias=b.get("alias"),
                                     kind=b.get("kind"), options=b.get("options"), sensitive=b.get("sensitive"),
                                     group=b.get("group"), per_company=b.get("per_company")))
        if b.get("value") is None:   # typing comes from this window: no echo while the user types
            app.bus.publish("facts", {})
        publish(None)
        return facts_view()

    @app.route("DELETE", "/api/facts/{fid}")
    def facts_remove(req: Request):
        facts_call(lambda: facts.remove(req.params["fid"]))
        facts_changed()
        return facts_view()

    @app.route("PUT", "/api/autofill/{site}/form-map")
    def form_map_set(req: Request):
        """Which of the user's facts answers one of the site's personal-information fields: `{"label", "to"}`, an
        answer for this site only `{"label", "value"}`, or `{"label", "auto": true}` to match it by wording again."""
        site, b = site_of(req), body(req)
        label = str(b.get("label") or "")
        entry = None if b.get("auto") else {"value": b["value"]} if "value" in b else {"to": b.get("to"), "rule": b.get("rule")}
        facts_call(lambda: fill.set_form_map(site.id, label, entry))
        publish(site.id)
        return full(site)

    @app.route("PUT", "/api/facts-company/{cid}")
    def facts_company(req: Request):
        """A company's own answer to a field answered per company (its page's 网申资料)."""
        b = body(req)
        facts_call(lambda: facts.set_company(req.params["cid"], str(b.get("field") or ""), str(b.get("value") or "")))
        app.bus.publish("facts", {})
        publish(None)
        return facts_view()

    @app.route("PUT", "/api/facts-relatives")
    def facts_relatives(req: Request):
        b = body(req)
        if b.get("entries") is not None and not isinstance(b["entries"], list):
            raise HttpError(400, "entries must be a list")
        facts.set_relatives(checked=b.get("checked"), entries=b.get("entries"))
        facts_changed()
        return facts_view()

    # ---- the user's supporting documents (证明材料, autofill/materials.py) --------------------------------
    def materials_view() -> dict:
        doc = studio.store.peek()
        entries = [{"id": str(e.get("id")), "section": str(e.get("section") or ""),
                    "title": model.tr(e.get("title"), "zh") or model.tr(e.get("title"), "en") or str(e.get("id"))}
                   for e in doc.get("entries") or [] if e.get("id")]
        return {"kinds": [{"id": k, "name": v["name"], "sensitive": bool(v.get("sensitive"))} for k, v in materials_mod.KINDS.items()],
                "items": materials.items(), "folder": str(materials.root), "entries": entries}

    def materials_call(fn: Callable[[], Any]) -> Any:
        try:
            out = fn()
        except KeyError as e:
            raise HttpError(404, t("No such document: {name}", name=str(e).strip("'\"")))
        except ValueError as e:
            raise HttpError(400, str(e))
        app.bus.publish("materials", {})
        return out

    @app.route("GET", "/api/materials")
    def materials_get(req: Request):
        return materials_view()

    @app.route("POST", "/api/materials")
    def materials_add(req: Request):
        """{paths: [...], kind}: copies of files the user picked (the window's own picker), each a document of `kind`."""
        b = body(req)
        paths = [str(p) for p in b.get("paths") or [] if str(p).strip()]
        if not paths:
            raise HttpError(400, "paths is a list of files")
        added, failed = [], []
        for p in paths:   # one that can't be read doesn't keep the others out, and is said
            try:
                added.append(materials_call(lambda p=p: materials.add(p, kind=str(b.get("kind") or "other")))["id"])
            except (HttpError, OSError) as e:
                if len(paths) == 1:
                    raise
                failed.append({"name": Path(p).name, "error": str(e.args[-1] if e.args else e)})
        return {**materials_view(), "added": added, "failed": failed}

    @app.route("PUT", "/api/materials/{mid}")
    def materials_set(req: Request):
        b = body(req)
        materials_call(lambda: materials.set(req.params["mid"], **{k: b.get(k) for k in ("kind", "name", "date", "entry", "note")}))
        return materials_view()

    @app.route("DELETE", "/api/materials/{mid}")
    def materials_remove(req: Request):
        materials_call(lambda: materials.remove(req.params["mid"]))
        return materials_view()

    @app.route("GET", "/api/materials/{mid}/file")
    def materials_file(req: Request):
        """The document itself, for its preview in the window."""
        m = materials_call(lambda: materials.get(req.params["mid"]))
        p = materials.path_of(m)
        if not p.is_file():
            raise HttpError(404, t("The file is missing"))
        return FileResponse(p)

    @app.route("POST", "/api/materials/{mid}/open")
    def materials_open(req: Request):
        """Opened in the computer's own app for its kind (an image viewer, a PDF reader)."""
        p = materials.path_of(materials_call(lambda: materials.get(req.params["mid"])))
        if not p.is_file():
            raise HttpError(404, t("The file is missing"))
        if os.name == "nt" and not os.environ.get("STUDIO_NO_SHELL"):
            os.startfile(str(p))   # noqa: S606 - the user's own document, in the data folder
        return {"ok": True}

    @app.route("POST", "/api/browser/materials")
    def materials_for_ai(req: Request):
        lines = ["The user's supporting documents (证明材料), for a site's upload fields (证件照, 成绩单, 获奖证书…). Upload one with "
                 "`upload <ref> \"<path>\"`; pick by what the field asks, the newest of a kind when several fit."]
        for m in materials.for_ai():
            extra = "".join(f"  {k}: {m[k]}" for k in ("date", "entry", "sensitive") if m.get(k))
            lines.append(f"- [{m['id']}] {m['kind']} · {m['name']}  path: {m['path']}{extra}")
        if len(lines) == 1:
            lines.append("(none yet: the user adds them in the window, 简历 → 证明材料)")
        return {"text": "\n".join(lines)}

    # what the AI reads and saves (`browser.py facts` / `fact` / `map`)
    def chat_site(req: Request) -> Site | None:
        return fill.site(str((chats.store.meta(req.headers.get("X-Resume-Studio-Chat") or "") or {}).get("site") or ""))

    def field_of(name: str) -> dict:
        n = str(name or "").strip()
        f = next((x for x in facts.fields() if x["id"] == n), None) or facts.find(n)
        if f is None:
            raise HttpError(404, f"no field “{n}”: see `facts` (`fact \"<a clear name>\" --new` adds one)")
        return f

    @app.route("POST", "/api/browser/facts")
    def facts_for_ai(req: Request):
        site = chat_site(req)
        here = site.company if site is not None and site.kind == "company" else ""
        lines = ["The user's applicant details (申请人信息): one structured answer per fact about the user, in the user's terms, "
                 "for every site. \"\" = not answered yet. Refer to a field by its id or name."]
        for f in facts.for_ai(here):
            extra = f"  aliases: {', '.join(f['aliases'][:6])}" if f["aliases"] else ""
            if f.get("per_company"):
                extra += f"  (answered per company: this is {site.name if site else 'this company'}'s answer)"
            opts = f"  options: {' | '.join(f['options'])}" if f.get("options") else ""
            lines.append(f"- [{f['id']}] {f['name']} ({f['kind']}{', sensitive' if f.get('sensitive') else ''}) = "
                         f"{json.dumps(f['value'], ensure_ascii=False)}{extra}{opts}")
        lines.append("- from the resume itself (never kept here): " + ", ".join(f"[{k}] {v}" for k, v in facts_mod.DERIVED_NAMES.items())
                     + "; [fresh:<year>] 是否<year>届毕业生")
        if site is not None and site.kind == "company":
            r = facts.relatives_at(site.company, fill._company_name(site))
            rel = ("the user said: no relatives at this company" if r == [] else
                   "unknown: the user hasn't said; ask them" if r is None else
                   "the user has relatives here: " + "; ".join(f"{e['relation']} {e['name']} {e['position']}".strip() for e in r))
            lines.append(f"- [relatives] relatives at {site.name} (亲属回避): {rel}")
        if site is not None:
            ff = fill.form_fields(site)
            if ff:
                lines += ["", f"{site.name}'s personal-information fields (as last read), and which fact answers each:"]
                for x in ff:
                    how = {"none": "NOT MATCHED", "site": "this site's own answer", "auto": f"→ [{x['to']}] by wording",
                           "set": f"→ [{x['to']}]" + (f" rule {json.dumps(x['rule'], ensure_ascii=False)}" if x["rule"] else "")}[x["how"]]
                    lines.append(f"- “{x['label']}”: {how} = {json.dumps(x['value'], ensure_ascii=False)}"
                                 + ("  (the fact has no answer yet)" if x["state"] == "unanswered" else ""))
        return {"text": facts.redact("\n".join(lines))}

    @app.route("POST", "/api/browser/fact")
    def fact_for_ai(req: Request):
        """`browser.py fact "<field>" --value v` saves the user's answer to a field of theirs; `fact "<a clear name>"
        --new [--group g] [--kind k] [--options a|b] [--example e] [--sensitive] [--per-company]` adds a field for a
        fact about the user in general."""
        b = body(req)
        name = str(b.get("label") or "").strip()
        if not name:
            raise HttpError(400, "give the field's name")
        here = chat_site(req)
        if b.get("new"):
            opts = [o.strip() for o in str(b.get("options") or "").split("|") if o.strip()]
            f = facts_call(lambda: facts.add(name, kind=str(b.get("kind") or ""), options=opts or None, sensitive=bool(b.get("sensitive")),
                                             group=str(b.get("group") or ""), example=str(b.get("example") or ""),
                                             per_company=bool(b.get("per_company"))))
            facts_changed()
            if b.get("value") is None:
                return {"text": f"added [{f['id']}] {f['name']} ({f['kind']}, group {f['group']}). Match a site's field to it with `map`."}
        else:
            f = field_of(name)
        if b.get("value") is not None:
            if f["sensitive"]:
                return {"text": f"“{f['name']}” is sensitive: the user enters it in the window (简历 → 申请人信息), never through you."}
            if f["per_company"]:
                if here is None or here.kind != "company":
                    raise HttpError(409, f"“{f['name']}” is answered per company: save it from a company's careers-site chat")
                facts_call(lambda: facts.set_company(here.company, f["id"], str(b["value"])))
            else:
                facts_call(lambda: facts.set(f["id"], value=str(b["value"])))
            facts_changed()
        g = next(x for x in facts.for_ai(here.company if here is not None and here.kind == "company" else "") if x["id"] == f["id"])
        return {"text": f"saved: [{g['id']}] {g['name']} = {json.dumps(g['value'], ensure_ascii=False)}"}

    @app.route("POST", "/api/browser/map")
    def map_for_ai(req: Request):
        """`browser.py map "<the site's field>" --to <field>` (with `--if ">=425" --yes 是 --no 否`, `--if filled`, or
        `--as "共青团员=中国共产主义青年团团员"`), or `--value "..."` for an answer that holds for this site only."""
        b = body(req)
        site = chat_site(req)
        if site is None:
            raise HttpError(409, "match a site's fields from that site's chat")
        label = str(b.get("label") or "").strip()
        if b.get("value") is not None:
            entry: dict = {"value": str(b["value"])}
        else:
            target = str(b.get("to") or "").strip()
            to = target if target in facts_mod.DERIVED or target == "relatives" or target.startswith("fresh:") else field_of(target)["id"]
            entry = {"to": to}
            cond = str(b.get("if") or "").strip()
            if cond:
                m = re.fullmatch(r"(>=|<=|!=|>|<|=)\s*(.+)|(filled)", cond)
                if not m:
                    raise HttpError(400, "--if is like \">=425\", \"=是\" or \"filled\"")
                entry["rule"] = {"op": m.group(3) or m.group(1), **({"than": m.group(2).strip()} if m.group(2) else {}),
                                 "yes": str(b.get("yes") or "是"), "no": str(b.get("no") or "否")}
            elif b.get("as"):
                pairs = [x.split("=", 1) for x in str(b["as"]).split("|") if "=" in x]
                entry["rule"] = {"as": {k.strip(): v.strip() for k, v in pairs}}
        facts_call(lambda: fill.set_form_map(site.id, label, entry))
        publish(site.id)
        x = next((y for y in fill.form_fields(site) if y["label"] == label), None)
        said = f" = {json.dumps(x['value'], ensure_ascii=False)}" if x else " (not on the site's last read: it counts once a read sees it)"
        return {"text": facts.redact(f"saved: {site.name}'s “{label}” is answered by {entry.get('to') or 'its own answer'}{said}")}

    # ---- push the ticked changes: by recorded recipes (no AI), else the AI records them as it goes ----------
    pushing: dict[str, bool] = {}

    def profile_url(st: dict) -> str:
        """Where the profile is: where it was last read, else the recorded route's first page."""
        pages = (st.get("route") or {}).get("pages") or [{}]
        return str((st.get("current") or {}).get("url") or pages[0].get("url") or "")

    def after_push(site: Site) -> None:
        fill.save(site.id, applying=[])
        publish(site.id)
        # see that the site now says it (and pick up anything else that changed there); not while it asks to sign in
        st = fill.load(site.id)
        if st.get("route") and not st.get("signed_out") and not checking.get(site.id):
            try:
                start_check(site)
            except HttpError:
                pass

    def failed_note(e: recipe.RecipeFailed) -> dict:
        return {"by": "recipe", "kind": e.kind, "step": e.step + 1 if e.step >= 0 else None, "what": e.what,
                "saved": e.saved}

    def push_one(site: Site, change: dict) -> recipe.RecipeFailed | None:
        """One change by its recipe, in the browser tab this thread works in; reported done only once read back."""
        fill.report(site, change["id"], "doing", by="recipe")
        publish(site.id)
        st = fill.load(site.id)
        try:
            try:
                said = recipe.push(browser, site, st, change, judge=judge)
            except recipe.RecipeFailed as e:
                if not (e.kind == "signed_out" and not e.saved and signed_in_by_recipe(site)):
                    raise
                said = recipe.push(browser, site, fill.load(site.id), change, judge=judge)   # signed in again: once more
        except recipe.RecipeFailed as e:
            fill.report(site, change["id"], "failed", str(e), **failed_note(e))
            fill.recipe_failed(site, change, e)
            if e.kind == "signed_out":
                fill.save(site.id, signed_out=True)
            publish(site.id)
            return e
        fill.report(site, change["id"], "done", said, by="recipe")
        publish(site.id)
        return None

    def ai_chat(site: Site, b: dict, items: list[dict], redo: list[str], on_done: Callable[[bool], None]) -> dict:
        st = fill.load(site.id)
        attachment = ""
        if any(i["section"] == "attachment" for i in items):
            try:
                attachment = str(fill.make_attachment(site))
            except Exception as e:   # noqa: BLE001 — the rest still goes up; this one says why it didn't
                fill.report(site, "attachment", "failed", t("The resume PDF couldn't be made: {error}", error=e))
        chat = start_chat(b, site, t("Update {site}", site=site.name), prompts.apply_message(site, len(items)),
                          prompts.apply_context(site, str(studio.store.path), items, profile_url(st), st, redo, attachment),
                          on_done, action="autofill_apply")
        fill.save(site.id, apply_chat=chat["id"])
        publish(site.id)
        return chat

    def run_pushes(site: Site, by_recipe: list[dict], by_ai: list[dict], redo: list[str], b: dict) -> None:
        stopped = False
        try:
            with browser.hold(), browser.acting(f"push:{site.id}"):
                for change in by_recipe:
                    if stopped:
                        fill.report(site, change["id"], "skipped", "", by="recipe")
                        continue
                    e = push_one(site, change)
                    stopped = e is not None and e.kind == "signed_out"
        except BrowserError as e:   # the browser itself went away: what is left waits for the next push
            for change in by_recipe:
                if (fill.load(site.id).get("applied") or {}).get(change["id"], {}).get("state") == "doing":
                    fill.report(site, change["id"], "failed", str(e), by="recipe", kind="browser")
            stopped = True
        finally:
            browser.give_back(f"push:{site.id}")   # made in the user's own page of the site: it goes back where they were
            pushing.pop(site.id, None)
        if by_ai and not stopped:
            fill.save(site.id, applying=[i["id"] for i in by_ai])
            try:
                ai_chat(site, b, by_ai, redo, lambda ok: after_push(site))
                return
            except HttpError as e:
                for i in by_ai:
                    fill.report(site, i["id"], "failed", str(e.args[-1] if e.args else e))
        after_push(site)

    @app.route("POST", "/api/autofill/{site}/apply")
    def apply(req: Request):
        """Push the ticked changes. One with a recorded recipe (and a read route to check it by) goes up by the recipe,
        no AI; the rest go to the AI, which records a recipe for each kind as it makes it. `only`: just these changes
        (ticked or not); `ai`: by the AI, recording their recipes anew (a recipe that broke)."""
        site, b = site_of(req), body(req)
        with start_once(site, t("Resume Studio is already making changes on {site}", site=site.name)):
            return start_push(site, b)

    def start_push(site: Site, b: dict) -> dict:
        view = fill.view(site)
        if not view["synced"]:
            raise HttpError(409, t("Check {site} for updates first", site=site.name))
        if view["conflicts"]:
            raise HttpError(409, t("Settle the conflicts first: a field was changed both here and on {site}", site=site.name))
        if pushing.get(site.id) or view["applying"]:
            raise HttpError(409, t("Resume Studio is already making changes on {site}", site=site.name))
        only = b.get("only")
        items = [i for i in view["pending"] if (i["id"] in only if isinstance(only, list) else i["checked"])]
        if not items:
            raise HttpError(409, t("Nothing is ticked"))
        bad = [i for i in items if any(f.get("bad_date") for f in i["fields"])]
        if bad:
            raise HttpError(409, t("The dates of these entries cannot be read. Pick a month for each first: {items}",
                                   items=", ".join(i["label"] for i in bad)))
        if any(i.get("empty") for i in items):
            raise HttpError(409, t("A new entry has nothing filled in yet. Complete it or untick it first."))
        bro(browser.leave_browse)   # the user asked for it: a window opened only to look around closes first
        over = [i for i in items if any(f.get("over") for f in i["fields"])]
        if over:
            raise HttpError(409, t("Shorten the text that is over {site}'s limit first: {items}", site=site.name,
                                   items=", ".join(i["label"] for i in over)))
        force_ai = bool(b.get("ai"))
        by_recipe = [] if force_ai else [i for i in items if i["via"] == "recipe"]
        by_ai = [i for i in items if i not in by_recipe]
        # a recipe recorded anew: the kinds the user sent to the AI, and the ones whose recipe broke
        redo = sorted({k for i in by_ai for k in recipe.keys_of(i)
                       if force_ai or k in (view.get("recipe_broken") or {})})
        # changes go up on the user's behalf: in a browser they can watch and take over, from the start (showing it
        # later would open it anew and lose what was typed)
        bro(lambda: browser.ensure(window=True))
        fill.save(site.id, applied={}, applying=[i["id"] for i in items])   # each push reports afresh
        if not by_recipe:
            try:
                chat = ai_chat(site, b, by_ai, redo, lambda ok: after_push(site))
            except HttpError:
                fill.save(site.id, applying=[])
                raise
            return {"mode": "claude", "chat": chat, "recipe": [], "ai": [i["id"] for i in by_ai]}
        pushing[site.id] = True
        publish(site.id)
        threading.Thread(target=run_pushes, args=(site, by_recipe, by_ai, redo, b), daemon=True,
                         name=f"autofill-push-{site.id}").start()
        return {"mode": "recipe" if not by_ai else "mixed", "chat": None,
                "recipe": [i["id"] for i in by_recipe], "ai": [i["id"] for i in by_ai]}

    @app.route("POST", "/api/autofill/{site}/recipe")
    def save_recipe(req: Request):
        """`browser.py recipe <site> <key>`: Claude's write recipe for one kind of change, checked and kept."""
        site, b = site_of(req), body(req)
        key = str(b.get("key") or "")
        r, errs = fill.set_recipe(site, key, b.get("recipe"))
        if errs:
            raise HttpError(400, "the recipe has problems:\n- " + "\n- ".join(errs))
        publish(site.id)
        return {"text": f"saved the {key} recipe ({len(r['steps'])} steps). Now make the change by it: "
                        f"`push {site.id} <change id>` (add `--dry` first to fill the dialog in without saving)."}

    @app.route("POST", "/api/autofill/{site}/push")
    def push_by_recipe(req: Request):
        """`browser.py push <site> <id>`: one approved change by its recipe, in the chat's own tab, read back by the
        route and reported. `dry`: fill it in, stop before saving, leave the dialog open."""
        site, b = site_of(req), body(req)
        cid = str(b.get("id") or "")
        change = next((i for i in fill.pending(site) if i["id"] == cid), None)
        if change is None:
            raise HttpError(404, f"no change {cid!r} waits to go up; use the ids from the approved list")
        if not fill.load(site.id).get("route"):
            raise HttpError(409, "no read route is recorded: a recipe's change is checked by reading it back")
        with browser.acting(req.headers.get("X-Resume-Studio-Chat")):
            if b.get("dry"):
                try:
                    recipe.push(browser, site, fill.load(site.id), change, dry=True, judge=judge)
                except recipe.RecipeFailed as e:
                    more = f" ({e.detail})" if e.detail else ""
                    return {"text": f"stopped at step {e.step + 1} ({e.what}): {e}{more}. Nothing was saved."}
                return {"text": "filled in by the recipe and NOT saved; the dialog is still open. Check it with "
                                "`snapshot --dialog`, close it without saving (its cancel button, or press Escape), "
                                "then fix the recipe or `push` for real."}
            e = push_one(site, change)
        if e is None:
            return {"text": f"done: {(fill.load(site.id).get('applied') or {}).get(cid, {}).get('note')}. Reported done."}
        where = f" at step {e.step + 1} ({e.what})" if e.step >= 0 else ""
        tail = ("Something may have been saved: snapshot the page and check before doing anything else."
                if e.saved else "Nothing was saved.")
        more = f" ({e.detail})" if e.detail else ""
        return {"text": f"failed{where}: {e}{more}. {tail} Reported failed; fix the recipe and send it again, "
                        "or make the change by hand and report it."}

    # ---- what Claude sends back (scripts/browser.py) --------------------------------------
    def check_text(site: Site, res: dict) -> str:
        if res.get("paused"):
            return str(res.get("error"))   # what to run while the user has the tab
        if not res.get("ok", True):
            return f"the route didn't read {site.name}: {res.get('error')}"
        v = fill.view(site)
        lines = [f"synced. {res.get('synced', 0)} change(s) from {site.name} came into the local copy; "
                 f"{res.get('conflicts', 0)} conflict(s); {len(v['pending'])} change(s) wait to go up. The local copy now has:"]
        for it in (v["local"] or {}).get("items") or []:
            lines.append(f"- {it['section']}: {profile.label_of(it['section'], it['fields'])}")
        lines.append(f"- skills: {len((v['local'] or {}).get('skills') or [])}; basics: {', '.join(k for k, x in ((v['local'] or {}).get('basics') or {}).items() if x) or '-'}")
        return "\n".join(lines)

    @app.route("POST", "/api/autofill/{site}/current")
    def current(req: Request):
        """Claude's own reading of the whole profile (when no route could be recorded)."""
        site = site_of(req)
        res, errs = fill.set_current(site, req.json())
        if errs:
            raise HttpError(400, "the profile JSON has problems:\n- " + "\n- ".join(errs))
        publish(site.id)
        return {"text": check_text(site, {"ok": True, **res})}

    @app.route("POST", "/api/autofill/{site}/route")
    def save_route(req: Request):
        """Claude's read route: saved, then run once on the live site; the answer is what it read."""
        site = site_of(req)
        r, errs = fill.set_route(site, req.json())
        if errs:
            raise HttpError(400, "the route has problems:\n- " + "\n- ".join(errs))
        site = fill.site(site.id) or site   # what it learned about the site (a site of the user's own)
        publish(site.id)
        st = fill.load(site.id)
        base, _ = fill.copies(site.id, st)
        try:
            with browser.acting(req.headers.get("X-Resume-Studio-Chat")):   # in the tab of the chat that sent it
                reading, scope = route.run(browser, site, r, base, judge=judge)
        except route.RouteBroken as e:
            if e.signed_out:
                return {"text": f"saved, but {site.name} is not signed in now ({e}). Run `signed-out {site.id}`, then "
                                f"`wait-signed-in {site.id}`, and send the route again once the user has signed in."}
            return {"text": f"saved, but running it failed{' on ' + e.page if e.page else ''}: {e}\nFix the script and send the route again."}
        return {"text": "saved. Running it read this (compare it with the page; when it matches, run `sync`):\n"
                        + json.dumps(facts.redact({"covers": scope, **reading}), ensure_ascii=False, indent=1)[:30000]
                        + needs_check_text(site, reading.get("url") or r["pages"][0]["url"])}

    @app.route("POST", "/api/autofill/{site}/sync")
    def sync_now(req: Request):
        """`browser.py sync <site>`: check for updates now, by the route, and say what came of it."""
        site = site_of(req)
        if not fill.load(site.id).get("route"):
            raise HttpError(409, "no route is recorded yet: send one with `route` first")
        return {"text": check_text(site, start_check(site, wait=True))}

    @app.route("POST", "/api/autofill/{site}/report")
    def report(req: Request):
        site, b = site_of(req), body(req)
        try:
            fill.report(site, str(b.get("id") or ""), str(b.get("state") or ""), str(b.get("note") or ""))
        except KeyError:
            raise HttpError(404, f"no change {b.get('id')!r} waits to go up; use the ids from the approved list")
        except ValueError as e:
            raise HttpError(400, str(e))
        publish(site.id)
        return {"text": "ok"}

    @app.route("POST", "/api/autofill/{site}/signed-out")
    def signed_out(req: Request):
        site = site_of(req)
        fill.save(site.id, signed_out=True)
        publish(site.id)
        return {"text": f"the window now asks the user to sign in to {site.name} in the browser window. Run "
                        f"`wait-signed-in {site.id}` now: it returns once they have, and you go on in the same reply "
                        "(the chat shows the user that you are waiting). Don't end your reply to ask them to tell you."}

    # ---- has the user signed in? Asked of the site (a recorded sign-in check), else the user says so ----
    # 国聘 (2026-11-15): the AI stopped to ask "tell me when you're signed in". Then a 北森 site (2026-11-15): the wait
    # took a sign-in dialog with no password field (a phone number and an SMS code) for "signed in", and the AI went
    # on clicking while the user was typing the code. Now the tab is the user's while they sign in, and only they, or
    # a check that asks the site's own server, give it back.
    PASSWORD_SHOWN = "async () => [...document.querySelectorAll('input[type=password]')].some((e) => e.offsetParent !== null)"

    def owner_of(url: str) -> Site | None:
        return next((s for s in fill.sites() if s.owns(url)), None)

    def by_check(url: str, site: Site | None) -> bool | None:
        """What the recorded sign-in check for this page says (None: none recorded, or no answer now)."""
        rec = checks.find(url, site or owner_of(url))
        if not rec:
            return None
        return signin.run(browser, str(rec.get("script") or ""), post=rec.get("post"))[0]

    def on_sign_in(site: Site | None, url: str) -> bool:
        """The page at `url` (open in this work's tab) asks to sign in. A sign-in check, when recorded, answers;
        else the signs: the site's own sign-in paths, an address that names one, a password field."""
        said = by_check(url, site) if url.startswith("http") else None
        if said is not None:
            return not said
        if (site and site.signed_out(url)) or sites_mod.login_url(url):
            return True
        if site is None:   # a page of a site not on the list: its address only (a password field there may be anything)
            return False
        try:
            with hand.exempt():
                return bool(browser.run_script(PASSWORD_SHOWN, timeout=5))
        except (BrowserError, UserHasControl):
            return False

    def signed_in_now(site: Site | None) -> None:
        if site and fill.load(site.id).get("signed_out"):
            fill.save(site.id, signed_out=False)
            publish(site.id)

    # ---- signing in again by the recorded sign-in recipe, with the password the browser saved (autologin.py) ----
    def confirm_for(url: str, owner: Site | None) -> Callable[[], bool | None]:
        """Is the user signed in on this work's page now: the site's sign-in check when it can answer there (it may
        not on the sign-in page, another host of the site), else False while the address is a sign-in page and None
        (nothing tells) otherwise."""
        chk = checks.find(url, owner)

        def confirm() -> bool | None:
            if chk:
                said = signin.run(browser, str(chk.get("script") or ""), post=chk.get("post"))[0]
                if said is not None:
                    return said
            said, _ = judge(owner, str(browser.here().get("url") or ""))
            return False if said is False else None
        return confirm

    def auto_sign_in(site: Site | None, url: str = "") -> autologin.Outcome | None:
        """Sign in by the recipe recorded for this page's site, in this work's tab. None: none is recorded, or the last
        one failed a moment ago (or the site refused the saved password) and the user hasn't signed in since."""
        try:
            url = url or str(browser.here().get("url") or "")
        except BrowserError:
            return None
        if not url.startswith("http"):
            return None
        owner = site or owner_of(url)
        key = signin.key_for(url, owner)
        rec = logins.get(key)
        if not autologin.may_try(rec):
            return None
        out = autologin.replay(browser, rec or {}, confirm_for(url, owner), owner.name if owner else host_of(url))
        logins.note(key, out)
        if out.ok:
            signed_in_now(owner)
            browser.keep_session_cookies()
        return out

    def signed_in_by_recipe(site: Site) -> bool:
        o = auto_sign_in(site)
        return o is not None and o.ok

    def after_manual(url: str, owner: Site | None) -> str:
        """The user signed in by hand: the cookies are kept, a recipe that failed may be tried again (they may have
        let the browser save the password), and the AI is told what is still to record."""
        logins.clear_failure(signin.key_for(url, owner))
        browser.keep_session_cookies()
        return record_check_text(url, owner)

    def recipe_hint(url: str, owner: Site | None) -> str:
        """For the AI on a page that asks to sign in: record the site's sign-in recipe first, when it has none."""
        key = signin.key_for(url, owner)
        rec = logins.get(key)
        b = prompts.cli(str(studio.store.path))
        if rec is None:
            return (f" No sign-in recipe is recorded for {key[7:]} yet. Before asking the user, record one on this sign-in "
                    f"page (`{b} sign-in-recipe --stdin`, as SKILL.md says): Resume Studio runs it at once, and when the "
                    "browser has the password saved it signs in by itself, now and every later time.")
        last = rec.get("last") or {}
        if last and not last.get("ok") and last.get("kind") == "broken":
            return (f" The recorded sign-in recipe for {key[7:]} failed at step {last.get('step')}: {last.get('text')}. "
                    f"Record it anew on this page (`{b} sign-in-recipe --stdin`) before asking the user.")
        return ""

    @app.route("POST", "/api/autofill/{site}/wait-signed-in")
    def wait_signed_in(req: Request):
        """`browser.py wait-signed-in <site>`: the chat's tab is the user's until they sign in. Back once they choose
        "I've signed in" (on the page's bar or in the chat), or the site's sign-in check says they are. At most 90 s a
        run, so the AI's command never times out; it runs it again while the user is still at it."""
        return wait_for_sign_in(site_of(req), req.headers.get("X-Resume-Studio-Chat") or "")

    @app.route("POST", "/api/browser/wait-signed-in")
    def wait_signed_in_any(req: Request):
        """`browser.py wait-signed-in` with no site: any site (a company's careers site, a page the AI found)."""
        return wait_for_sign_in(None, req.headers.get("X-Resume-Studio-Chat") or "")

    def host_of(url: str) -> str:
        m = re.match(r"https?://(?:www\.)?([^/:?#]+)", url or "")
        return m.group(1) if m else ""

    def again(site: Site | None) -> str:
        return f"`{prompts.cli(str(studio.store.path))} wait-signed-in{' ' + site.id if site else ''}`"

    def record_check_text(url: str, site: Site | None) -> str:
        """After a sign-in the user confirmed: no check is recorded for the site, so the AI records one now."""
        key = signin.key_for(url, site)
        if checks.all().get(key):
            return ""
        b = prompts.cli(str(studio.store.path))
        whose = f"the {key[7:]} recruiting system" if key.startswith("system:") else key[7:]
        return (f" No sign-in check is recorded for {whose} yet, so Resume Studio can't tell by itself when the user is "
                f"signed in there. Record one now, before going on: `{b} requests` lists the calls this page made; find the "
                "one whose answer is the signed-in user (a name, an id, a phone number), then "
                f"`{b} sign-in-check --stdin` with "
                "{\"script\": \"async (h) => { const r = await fetch('<that address>', {credentials: 'include'}); "
                "const j = await r.json(); return {signed_in: <true when j names a user>}; }\"}. "
                "When that call is a POST (some sites answer only a POST, such as 拼多多's account/info), the script makes "
                "the same POST with the same body and the JSON names it: {\"script\": ..., \"post\": [\"<its path>\"]}; "
                "the check may POST there and nowhere else, only where the page itself POSTs, and never to an address "
                "that changes something (log out, delete, save, send a code). "
                "It is run at once here (it must say true) and in a fresh browser with no sign-in (it must say false).")

    def needs_check_text(site: Site, url: str) -> str:
        """A route just recorded on a site with no sign-in check: without one, a check that fails later can't tell an
        expired sign-in from a route that broke (国聘 asks to sign in again often), so the AI records one now."""
        said = record_check_text(url, site)
        return "\n\nBefore `sync`:" + said if said else ""

    def plain_now() -> bool:
        """The user is signing in without remote control, or switching back from it (the browser is off for a
        moment in between: not the user closing it)."""
        return getattr(browser, "state", "") == "signin" or bool(getattr(browser, "returning", False))

    def wait_for_sign_in(site: Site | None, chat_id: str) -> dict:
        end = time.monotonic() + float(getattr(fill, "sign_in_wait", 90.0))
        try:
            with browser.acting(chat_id or None), hand.exempt():
                # the user signing in without remote control (sign-in mode): nothing to look at until they switch back
                plain = False
                while plain_now():
                    plain = True
                    if chat_id:
                        chats.wait_status(chat_id, t("Waiting for you to sign in in the browser window and switch back."),
                                          "signin", {"url": browser.signin_url, "site": site.id if site else ""})
                    if time.monotonic() > end:
                        return {"text": "not signed in yet: the user is signing in in the browser without remote control. "
                                        f"Run {again(site)} again at once; don't end your reply."}
                    time.sleep(1.5)
                if plain and getattr(browser, "state", "") != "running":   # checked before `here`, which starts it again
                    return {"text": "the user closed the sign-in window without switching back. Open the page "
                                    f"again; if it still asks to sign in, ask them in one line and run {again(site)}."}
                if plain and hasattr(browser, "adopt_window_tab"):
                    browser.adopt_window_tab()   # the page signed in on is this chat's (core/browser.py)
                here = bro(browser.here)
                url = str(here.get("url") or "")
                owner = site or owner_of(url)
                name = owner.name if owner else (host_of(url) or "the site")
                if plain:   # the user switched back themselves: that is their "I've signed in"
                    signed_in_now(owner)
                    return {"text": f"the user signed in without remote control and switched back; the tab is on {url}. Take "
                                    "a new snapshot, then go on." + after_manual(url, owner)}
                rec = checks.find(url, owner)
                if rec and signin.run(browser, str(rec.get("script") or ""), post=rec.get("post"))[0]:
                    signed_in_now(owner)   # the site says they are signed in already: no need to hand the tab over
                    return {"text": f"signed in: {name}'s sign-in check says the user is signed in. Go on with what you "
                                    "were doing (open the page again if this one still shows a sign-in)."}
                o = auto_sign_in(owner, url)
                if o is not None and o.ok:
                    return {"text": f"signed in: Resume Studio signed in to {name} by its recorded sign-in recipe, with the "
                                    "password the browser saved. Open the page you wanted again (this one may still show "
                                    "the sign-in), take a new snapshot, then go on."}
                # handed back since the last wait ended (the AI was told to run it again): that is the user's answer,
                # never a reason to ask them to sign in all over again
                if hand.took_back_sign_in(browser.current) is not None:
                    if (by_check(url, owner) if rec else None) is False:
                        return {"text": f"the user handed the tab back, but {name}'s sign-in check says they are not signed "
                                        "in. Take a snapshot: if the page still asks to sign in, ask them in one line and "
                                        f"run {again(site)} again."}
                    signed_in_now(owner)
                    logins.clear_failure(signin.key_for(url, owner))
                    return {"text": f"the user handed the tab back: they have signed in to {name}. Take a new snapshot "
                                    "before anything else (the page may have changed), then go on." + after_manual(url, owner)}
                # the user signs in where they can see it: a windowless browser opens anew with a window now, before
                # the tab is theirs (opening it later would restart the browser under their typing)
                if hand.get(browser.current).mode != "signin":   # once: a wait run again doesn't pull the window up again
                    bro(browser.front)
                    browser.claim()
                tid = browser.current
                hand.ask_sign_in(tid, name)
                signs = signin.Signs(browser) if not rec else None
                last_check = time.monotonic()
                while True:
                    # the chat's own line under "Working…": the reply waits on the user, it isn't stuck
                    if chat_id:
                        chats.wait_status(chat_id, t("Waiting for you to sign in to {site} in Resume Studio's browser.", site=name),
                                          "signin", {"url": url, "site": site.id if site else ""})
                    c = hand.wait_ai(tid, 1.5)
                    if tid not in browser.pages:
                        # the browser may be in the middle of switching to sign-in mode (closed, not yet reopened):
                        # it holds its lock through that, so the state read after it is the settled one
                        with browser.lock:
                            pass
                    if plain_now():
                        # the user chose "No code arriving?": the same browser without remote control. They switch
                        # back when they are signed in, and that is their "I've signed in"
                        while plain_now():
                            if chat_id:
                                chats.wait_status(chat_id, t("Waiting for you to sign in in the browser window and switch back."),
                                                  "signin", {"url": browser.signin_url, "site": site.id if site else ""})
                            if time.monotonic() > end:
                                return {"text": "not signed in yet: the user is signing in in the browser without remote "
                                                f"control. Run {again(site)} again at once; don't end your reply."}
                            time.sleep(1.5)
                        if getattr(browser, "state", "") != "running":   # they closed that window instead
                            return {"text": "the user closed the sign-in window without switching back. Open the page "
                                            f"again; if it still asks to sign in, ask them in one line and run {again(site)}."}
                        if hasattr(browser, "adopt_window_tab"):
                            browser.adopt_window_tab()   # the page signed in on is this chat's (core/browser.py)
                        signed_in_now(owner)
                        return {"text": "the user signed in without remote control and switched back. Take a new snapshot, "
                                        "then go on." + after_manual(url, owner)}
                    if tid not in browser.pages:
                        return {"text": "the user closed the tab the sign-in was in. Open the page again with `open`; if it "
                                        f"still asks to sign in, ask the user in one line and run {again(site)}."}
                    if c.mode == "ai":
                        hand.took_back_sign_in(tid)   # answered here: the next wait never takes it as a new hand-back
                        if c.back == "end":
                            return {"text": "the user stopped the wait. End your reply now."}
                        said = by_check(url, owner) if rec else None
                        if said is False:
                            return {"text": f"the user handed the tab back, but {name}'s sign-in check says they are not signed "
                                            "in. Take a snapshot: if the page still asks to sign in, ask them in one line and "
                                            f"run {again(site)} again."}
                        signed_in_now(owner)
                        logins.clear_failure(signin.key_for(url, owner))
                        if c.back == "check":
                            return {"text": f"signed in: {name}'s sign-in check says the user is signed in. Take a new "
                                            "snapshot, then go on with what you were doing."}
                        return {"text": f"the user handed the tab back: they have signed in to {name}. Take a new snapshot "
                                        "before anything else (the page may have changed), then go on." + after_manual(url, owner)}
                    if rec and time.monotonic() - last_check >= 3:
                        last_check = time.monotonic()
                        if by_check(url, owner):
                            hand.give(tid, "check")
                            continue
                    if signs is not None and signs.seen():
                        hand.detected(tid, "likely")
                    if time.monotonic() > end:
                        return {"text": f"not signed in yet: the user is still signing in to {name} (a code, a scan). Run "
                                        f"{again(site)} again at once, without ending your reply; the tab stays theirs and "
                                        "the window shows them that you are waiting."}
        finally:
            if chat_id:
                chats.wait_status(chat_id, None)

    @app.route("POST", "/api/browser/wait")
    def wait_user(req: Request):
        """`browser.py wait`: the user took over the chat's tab; back once they hand it back (at most 90 s a run)."""
        chat_id = req.headers.get("X-Resume-Studio-Chat") or ""
        tid = browser.tab_of.get(chat_id or None)
        c = hand.get(tid)
        if c.mode == "ai":
            return {"text": "the tab is yours: the user isn't using it. Go on."}
        c = hand.wait_ai(tid, float(getattr(fill, "sign_in_wait", 90.0)))
        if c.mode == "ai":
            if c.back == "end":
                return {"text": "the user stopped your reply's work in the browser. End your reply now."}
            return {"text": "the user handed the tab back. Take a new snapshot before anything else: they may have "
                            "changed the page. Then go on."}
        if c.mode == "signin":
            return {"text": f"the user is signing in: run {again(None)} instead."}
        return {"text": f"still the user's: they are using the page. Run `{prompts.cli(str(studio.store.path))} wait` "
                        "again at once, without ending your reply."}

    @app.route("POST", "/api/browser/control")
    def control(req: Request):
        """The user's own say over a chat's tab, from the chat (the page's bar does the same): `take` it, `give` it
        back (also "I've signed in"), or `stop` the AI's reply."""
        b = body(req)
        chat_id, action = str(b.get("chat") or ""), str(b.get("action") or "")
        tid = browser.tab_of.get(chat_id)
        if action not in ("take", "give", "stop"):
            raise HttpError(400, "action must be take, give or stop")
        if action == "stop":
            if tid:
                hand.give(tid, "end")
            stop_work(chat_id)
        elif action == "give" and browser.state == "signin":   # signed in without remote control: switch back
            bro(browser.end_sign_in)
        elif not tid:
            raise HttpError(409, t("This chat has no page open in the browser."))
        elif action == "take":
            hand.take(tid, "button")
        else:
            hand.give(tid, "button")
        return {"control": hand.get(tid).mode if tid else "ai"}

    @app.route("POST", "/api/browser/sign-in-check")
    def save_check(req: Request):
        """`browser.py sign-in-check`: the AI's check for "is the user signed in here", tested both ways first: on
        the chat's page (signed in: it must say true) and in a fresh browser context with no cookies (false)."""
        b = body(req)
        script = str(b.get("script") or "")
        raw_post = b.get("post") or []
        if not isinstance(raw_post, list):
            raw_post = [raw_post]
        post = [signin.post_address(p) for p in raw_post]
        errs = [f"\"post\" lists {p!r}: give the path the page POSTs to (/api/...) or its whole address"
                for p, a in zip(raw_post, post) if not a]
        post = [a for a in post if a]
        errs += signin.problems(script, post)
        if errs:
            raise HttpError(400, "the check has problems:\n- " + "\n- ".join(errs))
        chat_id = req.headers.get("X-Resume-Studio-Chat") or ""
        with browser.acting(chat_id or None):
            url = str(bro(browser.here).get("url") or "")
            if not url.startswith("http"):
                raise HttpError(409, "open a page of the site first (signed in), then send the check")
            site = owner_of(url)
            if post:
                # only where the page itself POSTs: its own call for the signed-in user, nothing the AI made up
                origin = "{0.scheme}://{0.netloc}".format(urlparse(url))
                seen = {"{0.scheme}://{0.netloc}{0.path}".format(urlparse(str(c.get("url") or "")))
                        for c in bro(lambda: browser.requests(0.0)) if str(c.get("method")).upper() == "POST"}
                missing = [p for p in post if (origin + p if p.startswith("/") else p) not in seen]
                if missing:
                    raise HttpError(409, f"the page didn't POST to {', '.join(missing)}: `requests` lists the calls it made. A "
                                         "check may only POST where the page itself does, to ask who is signed in.")
            yes, said = signin.run(browser, script, post=post)
            if yes is not True:
                raise HttpError(409, f"on this page, where the user is signed in, the check didn't say signed_in true: {said}. "
                                     "Fix it and send it again.")
            try:
                out = browser.run_signed_out(url, signin.guarded(script, post))
            except BrowserError as e:
                raise HttpError(409, f"the check couldn't be tried without a sign-in: {e}")
            if not (isinstance(out, dict) and out.get("signed_in") is False):
                raise HttpError(409, "in a fresh browser with no sign-in the check didn't say signed_in false: "
                                     + json.dumps(out, ensure_ascii=False)[:300] + ". It must ask the server about the "
                                     "signed-in user, not read something every visitor has.")
        key = signin.key_for(url, site)
        checks.save(key, script, url, post)
        whose = f"every company on {key[7:]}" if key.startswith("system:") else key[7:]
        return {"text": f"saved: the sign-in check for {whose}. It said true here and false without a sign-in. From now "
                        "on Resume Studio knows by itself when the user has signed in there."}

    @app.route("POST", "/api/browser/sign-in-recipe")
    def save_sign_in_recipe(req: Request):
        """`browser.py sign-in-recipe`: the AI's recipe for signing in to the site on the chat's page with the password
        the browser saved, checked, then run at once on that page (signed out). Kept unless the page isn't as the
        recipe says; when the browser has no password saved yet, it is kept for the next time."""
        b = body(req)
        data = b.get("recipe") if isinstance(b.get("recipe"), dict) else b
        chat_id = req.headers.get("X-Resume-Studio-Chat") or ""
        with browser.acting(chat_id or None):
            url = str(bro(browser.here).get("url") or "")
            if not url.startswith("http"):
                raise HttpError(409, "open the site's sign-in page first (signed out), then send the recipe")
            owner = owner_of(url)
            key = signin.key_for(url, owner)
            rec, errs = autologin.validate(data, key)
            if errs:
                raise HttpError(400, "the sign-in recipe has problems:\n- " + "\n- ".join(errs))
            confirm = confirm_for(url, owner)
            if confirm() is True:
                raise HttpError(409, "the user is signed in on this page now: a sign-in recipe is recorded and tried while "
                                     "the site asks to sign in. Record it the next time it does.")
            name = owner.name if owner else host_of(url)
            o = autologin.replay(browser, rec, confirm, name)
        b_cli = prompts.cli(str(studio.store.path))
        wait = f"`{b_cli} wait-signed-in{' ' + owner.id if owner else ''}`"
        if o.kind in ("broken", "browser", "user"):
            more = f" ({o.detail})" if o.detail else ""
            raise HttpError(409, f"not saved: at step {o.step + 1} ({autologin.describe(rec['steps'][o.step]) if 0 <= o.step < len(rec['steps']) else 'the end'}): "
                                 f"{o.text}{more}. Take a snapshot, fix the recipe and send it again.")
        logins.save(key, rec, url, o)
        whose = f"every company on {key[7:]}" if key.startswith("system:") else key[7:]
        if o.ok:
            signed_in_now(owner)
            browser.keep_session_cookies()
            return {"text": f"saved: the sign-in recipe for {whose}, and it signed in just now ({o.text}). From now on "
                            "Resume Studio signs in there by itself whenever the site asks. Open the page you wanted again "
                            "and go on." + record_check_text(url, owner)}
        if o.kind == "no_password":
            return {"text": f"saved: the sign-in recipe for {whose}. It couldn't sign in now: {o.text}. Tell the user in one "
                            "line to sign in in Resume Studio's browser and to choose Save when the browser offers to save "
                            f"the password (from then on Resume Studio signs in by itself), then run {wait}."}
        if o.kind == "verify":
            return {"text": f"saved: the sign-in recipe for {whose}. It filled the saved password and pressed sign-in, and "
                            f"{o.text}: that is the user's. Ask them in one line to complete it in Resume Studio's browser, "
                            f"then run {wait}."}
        if o.kind == "rejected":
            return {"text": f"saved: the sign-in recipe for {whose}, but {o.text}. Tell the user in one line to sign in "
                            "in Resume Studio's browser and to update the saved password when the browser offers, then "
                            f"run {wait}."}
        return {"text": f"saved: the sign-in recipe for {whose}, but {o.text}. Take a screenshot: if the page still asks "
                        f"to sign in, fix the recipe and send it again, or ask the user in one line and run {wait}."}

    # ---- the browser itself ----------------------------------------------------------------
    @app.route("GET", "/api/browser")
    def browser_status(req: Request):
        return browser.status()

    @app.route("POST", "/api/browser/start")
    def browser_start(req: Request):
        bro(browser.leave_browse)
        bro(browser.ensure)
        bro(browser.front)
        browser.claim()
        return browser.status()

    @app.route("POST", "/api/browser/keep")
    def browser_keep(req: Request):
        """The user keeps a browser that was about to close itself: it is theirs now."""
        browser.claim()
        return browser.status()

    @app.route("POST", "/api/browser/stop")
    def browser_stop(req: Request):
        browser.stop()
        return browser.status()

    @app.route("POST", "/api/browser/sign-in")
    def browser_sign_in(req: Request):
        """Sign-in mode: the same profile as a plain browser (no remote control), for sites that refuse one."""
        bro(lambda: browser.sign_in(str(body(req).get("url") or "")))
        return browser.status()

    @app.route("POST", "/api/browser/plain/front")
    def browser_plain_front(req: Request):
        """The browser chip, while a plain window is open: switch to that window (never close it, as showing the
        controlled browser would). When no window of it can be brought forward, a site looked around in is handed
        its address again, which the running browser opens in its own window."""
        if browser.state != "signin":
            raise HttpError(409, t("No separate browser window is open."))
        if not browser.front_plain() and browser.signin_purpose == "browse" and browser.signin_url:
            bro(lambda: browser.sign_in(browser.signin_url, purpose="browse"))
        return browser.status()

    @app.route("POST", "/api/browser/sign-in/done")
    def browser_signed_in(req: Request):
        bro(browser.end_sign_in)
        return browser.status()

    def inside_data(path: str) -> str:
        p = Path(path).expanduser().resolve()
        exported = p.suffix.lower() == ".pdf" and p.is_relative_to(studio.export_dir().resolve())   # it may lie elsewhere
        if not exported and not p.is_relative_to(studio.data_dir.resolve()):
            raise HttpError(403, f"only files in {studio.data_dir} can be uploaded (exported resumes live there)")
        if not p.is_file():
            raise HttpError(404, f"no such file: {p}")
        return str(p)

    @app.route("GET", "/api/browser/shot/{name}")
    def shot(req: Request):
        """A screenshot Claude took, for its step in the chat."""
        name = req.params["name"]
        path = shots / name
        if not re.fullmatch(r"shot-\d+\.png", name) or not path.is_file():
            raise HttpError(404, t("That screenshot is gone"))
        return FileResponse(path)

    @app.route("POST", "/api/browser/do")
    def do(req: Request):
        """One command from scripts/browser.py; the answer is text for Claude."""
        b = body(req)
        cmd = str(b.get("cmd") or "")
        ref = str(b.get("ref") or "")

        def run() -> Any:
            if cmd == "open":
                return browser.open(str(b.get("url") or ""), new_tab=bool(b.get("new_tab")))
            if cmd == "snapshot":
                within = "dialog" if b.get("dialog") else (str(b["within"]) if b.get("within") else None)
                return browser.snapshot(within, int(b.get("max") or 60000))
            if cmd == "text":
                return browser.text()
            if cmd == "extract":
                return {"data": browser.run_script(str(b.get("script") or ""), timeout=90)}
            if cmd == "click":
                return browser.click(ref)
            if cmd == "hover":
                return browser.hover(ref)
            if cmd == "type" and b.get("fact"):
                # an answer from the applicant details, typed by Resume Studio itself: a sensitive one never passes the AI
                label = str(b["fact"])
                site = fill.site(str((chats.store.meta(req.headers.get("X-Resume-Studio-Chat") or "") or {}).get("site") or ""))
                if site is not None:
                    value, _ = fill.form_answer(site, label)
                else:
                    value = str((facts.find(label) or {}).get("value") or "")
                if not value:
                    raise HttpError(409, f"no answer is saved for “{label}”: ask the user (or, for a sensitive one, have "
                                         "them fill it in the window under 简历 → 申请人信息), then type it again")
                return browser.type(ref, value, clear=not b.get("append"), stay=bool(b.get("stay")))
            if cmd == "type":
                return browser.type(ref, str(b.get("text") or ""), clear=not b.get("append"), stay=bool(b.get("stay")))
            if cmd == "select":
                return browser.select(ref, str(b.get("option") or ""))
            if cmd == "press":
                return browser.press(str(b.get("key") or ""))
            if cmd == "scroll":
                return browser.scroll(ref or None, int(b.get("dy") or 600))
            if cmd == "upload":
                return browser.upload(ref, [inside_data(str(f)) for f in b.get("files") or []])
            if cmd == "screenshot":
                shots.mkdir(parents=True, exist_ok=True)
                for old in sorted(shots.glob("shot-*.png"))[:-199]:   # the chats show the recent ones
                    old.unlink(missing_ok=True)
                return browser.screenshot(shots / f"shot-{int(time.time() * 1000)}.png", full=bool(b.get("full")))
            if cmd == "tabs":
                return {"tabs": browser.tabs()}
            if cmd == "tab":
                return browser.use_tab(int(b.get("index") or 0))
            if cmd == "back":
                return browser.back()
            if cmd == "front":                             # shown to the user: theirs to close
                browser.front()
                browser.claim()
                return browser.here()
            if cmd == "requests":
                calls = browser.requests(api_only=not b.get("all"))[-int(b.get("max") or 60):]
                if not calls:
                    return {"text": "no requests from this page yet (open or reload it first)"}
                return {"text": "\n".join(f"{c['method']} {c['status'] if c['status'] is not None else '…'} "
                                          f"{c['type'] or '-'} {c['url'][:300]}" for c in calls)}
            raise HttpError(400, f"unknown command {cmd!r}")

        # Sign-in mode (a plain browser, without remote control) closes the browser the user may be signing in
        # with: only the user switches to it, from the window (2026-11-15: the AI switched on its own and the
        # half-typed sign-in was gone)
        if cmd == "sign-in":
            raise HttpError(409, "only the user switches the browser to sign-in mode (it closes the page they may be "
                                 "signing in on). If the sign-in fails in this browser (a code never arrives), tell them in "
                                 "one line that they can choose \"No code arriving?\" in the window, and keep waiting with "
                                 "`wait-signed-in`.")

        # each chat works in a browser tab of its own (scripts/browser.py sends its id): two chats, or a chat and a
        # check for updates, never land on each other's page
        with browser.acting(req.headers.get("X-Resume-Studio-Chat")):
            browser.take_waited()
            r = bro(run)
            # a chat's site that was waiting for a sign-in: a page of the site that isn't one clears it, so the window
            # stops asking (it waited for the next full read, 2026-11-15)
            chat_site = fill.site(str((chats.store.meta(req.headers.get("X-Resume-Studio-Chat") or "") or {}).get("site") or ""))
            if chat_site and isinstance(r, dict) and r.get("url") and fill.load(chat_site.id).get("signed_out") \
                    and chat_site.owns(str(r["url"])) and not on_sign_in(chat_site, str(r["url"])):
                signed_in_now(chat_site)
            # a page that asks to sign in is said to the AI where it lands, with what to do: wait in this reply (the
            # chat shows the user it waits), never end the reply asking to be told (2026-11-15: the chat just stopped)
            if cmd in ("open", "click", "back", "tab", "press", "snapshot") and isinstance(r, dict) and str(r.get("url") or "").startswith("http"):
                here_url = str(r["url"])
                owner = owner_of(here_url)
                if on_sign_in(owner, here_url):
                    o = auto_sign_in(owner, here_url)
                    if o is not None and o.ok:
                        lead = ("this page asked to sign in, and Resume Studio signed in by the site's recorded sign-in "
                                "recipe, with the password the browser saved. Open the page you wanted again and go on.")
                    else:
                        if owner:
                            fill.save(owner.id, signed_out=True)
                            publish(owner.id)
                        why = f" The recorded sign-in recipe didn't sign in: {o.text}." if o is not None else ""
                        lead = ("this page asks to sign in." + why + recipe_hint(here_url, owner) + " Tell the user in "
                                "one line to sign in in Resume Studio's browser, then "
                                f"run `wait-signed-in{' ' + owner.id if owner else ''}` and go on in this same reply once it returns; "
                                "never type a password or code, and never end your reply to wait.")
                    r["note"] = f"{r['note']} {lead}" if r.get("note") else lead
            # time spent queuing is said, so the AI never takes it for the site being slow or unreadable
            waited = {k: v for k, v in browser.take_waited().items() if v >= 2}
            if waited and isinstance(r, dict):
                say = "; ".join(f"{round(v)} s for {k}" for k, v in waited.items())
                lead = f"this command first waited {say}: that was the browser being busy, not this page being slow."
                r["note"] = f"{r['note']} {lead}" if r.get("note") else lead
            return facts.redact(r)   # a sensitive answer the page shows is never said to the AI

    return fill
