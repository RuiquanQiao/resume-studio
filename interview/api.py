"""The Interviews workspace's routes (docs/INTERVIEW.md). Claude writes interviews with scripts/interviews.py, straight
to the file; a watcher tells the window, so a change from anywhere shows up by itself. The questions on a resume entry
are changed here one at a time (never the whole entry), so the resume editor and Claude's edits in between survive."""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

from core.chat import ChatRunner
from core.i18n import t
from core.server import App, HttpError, Request
from core.watcher import SignatureWatcher
from resume import model
from resume.service import Studio

from . import prompts
from . import store as qs
from .store import Interviews


def app_info(hunt: Any, app_id: str) -> dict:
    """What an interview shows of its application: read from the tracker, never copied. {} when it is gone."""
    if not app_id or hunt is None:
        return {}
    try:
        a = hunt.application(app_id)
    except KeyError:
        return {"gone": True}
    try:
        c = hunt.company(a["company"])
    except KeyError:
        c = {}
    sent = a.get("sent") or []
    today = date.today().isoformat()
    rounds = [e for e in a.get("schedule") or [] if e.get("kind") != "apply" and e.get("at")]
    nxt = next((e for e in rounds if str(e["at"])[:10] >= today), None)
    return {"company": c.get("name") or "", "company_id": c.get("id") or "", "role": a.get("role") or "",
            "status": a.get("status") or "", "jd": a.get("jd") or "", "url": a.get("url") or "",
            "subset": a.get("subset") or c.get("subset") or (sent[-1].get("subset") if sent else "") or "",
            "rounds": [{"kind": e.get("kind") or "", "title": e.get("title") or "", "at": e.get("at") or ""} for e in rounds],
            "next": {"kind": nxt.get("kind") or "", "title": nxt.get("title") or "", "at": nxt["at"]} if nxt else None}


def register(app: App, studio: Studio, chats: ChatRunner, hunt: Any = None, *,
             watch_interval: float = 0.5) -> tuple[Interviews, SignatureWatcher]:
    ivs = Interviews(studio.store.state_dir)
    publish = lambda: app.bus.publish("interview", {})  # noqa: E731
    watcher = SignatureWatcher(ivs.signature, publish, interval=max(watch_interval, 0.5))
    watcher.start()
    chats.notes.append(lambda: prompts.tools_note(str(studio.store.path), ivs))

    def body(req: Request) -> dict:
        b = req.json()
        if not isinstance(b, dict):
            raise HttpError(400, "body must be a JSON object")
        return b

    def guard(fn: Callable[[], Any]) -> Any:
        try:
            out = fn()
        except KeyError as e:
            raise HttpError(404, str(e).strip("'\""))
        except ValueError as e:
            raise HttpError(400, str(e))
        publish()
        return out

    def listing() -> dict:
        out = []
        for iv in ivs.all():
            out.append({**iv, "info": app_info(hunt, iv.get("app") or "")})
        return {"interviews": out, "cats": list(qs.CATS), "general": qs.GENERAL}

    @app.route("GET", "/api/interviews")
    def get_all(req: Request):
        return listing()

    @app.route("POST", "/api/interviews")
    def open_one(req: Request):
        """The interview of an application ({app}): the one there is, or a new one."""
        b = body(req)
        if hunt is not None:
            try:
                hunt.application(str(b.get("app") or ""))
            except KeyError as e:
                raise HttpError(404, str(e).strip("'\""))
        iv, made = guard(lambda: ivs.open_for(str(b.get("app") or "")))
        return {**listing(), "id": iv["id"], "made": made}

    @app.route("DELETE", "/api/interviews/{iid}")
    def delete(req: Request):
        guard(lambda: ivs.delete(req.params["iid"]))
        return listing()

    @app.route("POST", "/api/interviews/{iid}/questions")
    def add(req: Request):
        """A question ({cat, q}) or, with `path`, a follow-up of that question."""
        b = body(req)
        item = {"cat": b.get("cat"), "q": b.get("q") or "", "a": b.get("a") or "", "asked": b.get("asked")}
        guard(lambda: ivs.add(req.params["iid"], [item], b.get("path")))
        return listing()

    @app.route("PUT", "/api/interviews/{iid}/questions")
    def edit(req: Request):
        b = body(req)
        fields = {k: b[k] for k in ("q", "a", "status", "cat", "asked") if k in b}
        guard(lambda: ivs.edit(req.params["iid"], b.get("path"), fields))
        return {"ok": True}

    # ---- records: mock interviews and real rounds -----------------------------------------------
    @app.route("POST", "/api/interviews/{iid}/sessions")
    def session_add(req: Request):
        """A record the user starts: a real round ({kind: "real", round, at}) to review."""
        b = body(req)
        rec = guard(lambda: ivs.add_session(req.params["iid"], b))
        return {**listing(), "session": rec["id"]}

    @app.route("PUT", "/api/interviews/{iid}/sessions/{sid}")
    def session_edit(req: Request):
        b = body(req)
        fields = {k: b[k] for k in ("round", "at", "notes", "items") if k in b}
        guard(lambda: ivs.edit_session(req.params["iid"], req.params["sid"], fields))
        return {"ok": True}

    @app.route("DELETE", "/api/interviews/{iid}/sessions/{sid}")
    def session_delete(req: Request):
        guard(lambda: ivs.delete_session(req.params["iid"], req.params["sid"]))
        return listing()

    @app.route("POST", "/api/interviews/{iid}/questions/remove")
    def remove(req: Request):
        guard(lambda: ivs.remove(req.params["iid"], body(req).get("path")))
        return listing()

    # ---- an entry's own questions (resume.yaml), one at a time --------------------------------
    def on_entry(eid: str, fn: Callable[[list], Any]) -> dict:
        with studio.store.lock:
            doc, _ = studio.store.load()
            e = model.get_item(doc, "entry", eid)
            if e is None:
                raise HttpError(404, t("Entry not found"))
            if e.get("interview") is None:
                e["interview"] = []
            try:
                fn(e["interview"])
            except KeyError as x:
                raise HttpError(404, str(x).strip("'\""))
            except ValueError as x:
                raise HttpError(400, str(x))
            if not e["interview"]:
                del e["interview"]
            studio.store.save(doc)
        return studio.state()

    @app.route("POST", "/api/entries/{eid}/questions")
    def entry_add(req: Request):
        b = body(req)
        return on_entry(req.params["eid"], lambda xs: qs.add(xs, [{"q": b.get("q") or "", "a": b.get("a") or "", "asked": b.get("asked")}],
                                                            b.get("path"), cats=False))

    @app.route("PUT", "/api/entries/{eid}/questions")
    def entry_edit(req: Request):
        b = body(req)
        fields = {k: b[k] for k in ("q", "a", "status", "asked") if k in b}
        return on_entry(req.params["eid"], lambda xs: qs.edit(xs, b.get("path"), fields, cats=False))

    @app.route("POST", "/api/entries/{eid}/questions/remove")
    def entry_remove(req: Request):
        path = body(req).get("path")
        out = on_entry(req.params["eid"], lambda xs: qs.remove(xs, path))
        guard(lambda: ivs.entry_removed(req.params["eid"], path))
        return out

    return ivs, watcher
