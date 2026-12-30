"""HTTP routes for the resume UI."""
from __future__ import annotations

import base64
import json
import threading
from contextlib import ExitStack
from pathlib import Path

from ruamel.yaml.error import YAMLError

from core import agents, session_lifecycle
from core.agents import AgentHub
from core.chat import IMAGE_TYPES, MODES, ChatRunner, valid_effort, valid_mode, valid_model
from core.i18n import t
from core.server import App, FileResponse, HttpError, Request, guess_type
from interview import prompts as iv_prompts
from interview import store as iv_store

from . import evidence, model, prompts
from .evidence import EvidenceTracker
from .service import Conflict, Gone, Studio


def register(app: App, studio: Studio, chats: ChatRunner, tracker: EvidenceTracker, hub: AgentHub,
             prefs=None) -> None:
    # one compile at a time per build folder (a subset, the subset measured in another language, a kept
    # version): the preview and the other language's line counts compile side by side
    render_locks: dict[str, threading.Lock] = {}
    locks_lock = threading.Lock()

    def render_lock(build: str) -> threading.Lock:
        with locks_lock:
            return render_locks.setdefault(build, threading.Lock())

    def default_agent() -> str:
        """The agent a new chat runs on: the last one picked in this app (Claude Code at first)."""
        picked = ((prefs.load().get("chat_defaults") if prefs else None) or {}).get("agent")
        return agents.get(picked).id

    chats.default_agent = default_agent
    # ai_new_chat: a button that asks the AI starts a chat of its own (on unless turned off in Settings): a long
    # chat sends its whole history again with every message, and once its cache has expired all of it counts in full
    studio.extra_state = lambda: {"claude": {"available": chats.available(default_agent()), "running": chats.running(),
                                             "ai_new_chat": (prefs.load().get("ai_new_chat") if prefs else None) is not False}}

    def body(req: Request) -> dict:
        data = req.json()
        if not isinstance(data, dict):
            raise HttpError(400, "body must be a JSON object")
        return data

    # ---- data ------------------------------------------------------------
    @app.route("GET", "/api/state")
    def state(req: Request):
        try:
            return studio.probe()
        except (OSError, ValueError, YAMLError) as e:   # broken by hand, or no resume: the window says so (cannotOpen)
            raise HttpError(422, t("This file can't be read as a resume: {error}", error=e))

    @app.route("PUT", "/api/item")
    def put_item(req: Request):
        b = body(req)
        kind = b.get("kind")
        if kind not in model.KINDS:
            raise HttpError(400, f"unknown kind {kind}")
        try:
            renames = b.get("renames") if isinstance(b.get("renames"), dict) else None
            return studio.update_item(kind, b.get("id"), b.get("data"), b.get("base"), renames)
        except Conflict as c:
            raise HttpError(409, t("This item was just changed elsewhere (the AI or another window)"), {"current": c.current})
        except Gone as e:
            raise HttpError(410, str(e))
        except (KeyError, ValueError) as e:
            raise HttpError(400, str(e.args[0]) if e.args else str(e))

    @app.route("POST", "/api/put-back")
    def put_back(req: Request):
        """A subset or an entry deleted a moment ago, back as it was ({kind, data, at, refs})."""
        b = body(req)
        if b.get("kind") not in ("entry", "subset") or not isinstance(b.get("data"), dict):
            raise HttpError(400, "kind and data required")
        try:
            return studio.put_back(b["kind"], b["data"], int(b.get("at") or 0), b.get("refs") or {})
        except ValueError as e:
            raise HttpError(400, str(e))

    @app.route("POST", "/api/subsets/{vid}/contact")
    def hide_contact(req: Request):
        b = body(req)
        try:
            return studio.hide_contact(req.params["vid"], int(b.get("index") or 0), str(b.get("label") or ""), bool(b.get("hide")))
        except Conflict as c:
            raise HttpError(409, t("This item was just changed elsewhere (the AI or another window)"), {"current": c.current})
        except KeyError as e:
            raise HttpError(404, str(e.args[0]))

    @app.route("POST", "/api/entries")
    def new_entry(req: Request):
        b = body(req)
        new_id, s = studio.create_entry(str(b.get("section") or "projects"))
        return {"id": new_id, **s}

    @app.route("POST", "/api/entries/{entry_id}/move")
    def move_entry(req: Request):
        try:
            return studio.move_entry(req.params["entry_id"], int(body(req).get("dir") or 0))
        except KeyError as e:
            raise HttpError(404, str(e))

    @app.route("DELETE", "/api/entries/{entry_id}")
    def del_entry(req: Request):
        return studio.delete_entry(req.params["entry_id"])

    @app.route("POST", "/api/subsets")
    def new_subset(req: Request):
        b = body(req)
        try:
            vid, s = studio.create_subset(b.get("copy_from"), b.get("id"), b.get("label"))
        except ValueError as e:
            raise HttpError(400, str(e))
        return {"id": vid, **s}

    @app.route("DELETE", "/api/subsets/{vid}")
    def del_subset(req: Request):
        try:
            return studio.delete_subset(req.params["vid"])
        except ValueError as e:
            raise HttpError(400, str(e))

    # ---- rendering -------------------------------------------------------
    @app.route("POST", "/api/subsets/{vid}/render")
    def render(req: Request):
        with render_lock(req.params["vid"]):
            try:
                return studio.render(req.params["vid"])
            except KeyError as e:
                raise HttpError(404, str(e))

    @app.route("POST", "/api/subsets/{vid}/measure")
    def measure(req: Request):
        """Line counts for the language being edited when the preview shows the other one."""
        lang = str(body(req).get("lang") or "")
        if not lang:
            raise HttpError(400, t("Missing language"))
        with render_lock(f"{req.params['vid']}@{lang}"):
            try:
                r = studio.render(req.params["vid"], lang=lang, pdf=False)
            except KeyError as e:
                raise HttpError(404, str(e))
        return {"ok": r["ok"], "lang": r["lang"], "lines": r["lines"], "meta": r.get("meta") or {}, "missing": r["missing"]}

    @app.route("POST", "/api/subsets/{vid}/check")
    def check(req: Request):
        """After an AI button's chat: is the resume still right in the languages it touched (service.check)?
        `say` is the one line the window shows; `again`, what goes back to the AI when it is not."""
        b = body(req)
        vid = req.params["vid"]
        doc, _ = studio.store.load()
        all_langs = [str(l) for l in (doc.get("settings") or {}).get("languages") or ["en"]]
        langs = [str(l) for l in b.get("langs") or all_langs if str(l) in all_langs] or all_langs
        ids = [str(i) for i in b["entries"]] if isinstance(b.get("entries"), list) else None
        try:
            with ExitStack() as held:
                for l in langs:
                    held.enter_context(render_lock(f"{vid}@{l}"))
                r = studio.check(vid, langs, ids)
        except KeyError as e:
            raise HttpError(404, str(e).strip("'\""))
        if r["ok"] is None:
            return {**r, "say": "", "again": ""}
        lo, hi = r["range"]
        names = {l: prompts.lang_name(l) for l in langs}
        rows = []
        for x in r["langs"]:
            if x["over"]:
                rows.append(t("{lang}: the resume runs to {n} pages", lang=names[x["lang"]], n=x["pages"]))
            for sb in x.get("meta") or []:
                v = {"lang": names[x["lang"]], "entry": sb["title"] or "", "pct": round(sb["fill"] * 100), "lo": round(lo * 100)}
                if sb["short"]:
                    rows.append(t("{lang}: the subtitle and tech line of “{entry}” fills {pct}% of a line, under {lo}%", **v))
                elif sb["kind"] == "tech":
                    rows.append(t("{lang}: the subtitle and tech line of “{entry}” runs past one line ({pct}% of a line)", **v))
                else:
                    rows.append(t("{lang}: a line under the title of “{entry}” runs past one line ({pct}% of a line)", **v))
            for bl in x["bullets"]:
                rows.append(t("{lang}: bullet {n} of “{entry}” fills {pct}% of a line, outside {lo}–{hi}%",
                              lang=names[x["lang"]], n=bl["index"] + 1, entry=bl["title"] or "", pct=round(bl["fill"] * 100),
                              lo=round(lo * 100), hi=round(hi * 100)))
        if r["ok"]:
            v = {"langs": t(", ").join(names.values()), "lo": round(lo * 100), "hi": round(hi * 100)}
            say = (t("Checked in {langs}: every bullet within {lo}–{hi}%", **v) if r["full_set"] else
                   t("Checked in {langs}: one page, every bullet within {lo}–{hi}%", **v))
            return {**r, "say": say, "again": ""}
        found = t("Not done yet. The window checked the resume and found:") + "\n" + "\n".join("- " + x for x in rows)
        # `shown`: what the chat shows of the message that sends it back, the findings without the instruction
        return {**r, "say": t("Still wrong after the AI finished: {n} problem", "Still wrong after the AI finished: {n} problems", n=len(rows)),
                "shown": found,
                "again": found + "\n" + t("Fix each of these, run the check for every language again, and stop only when it lists nothing.")}

    @app.route("GET", "/api/subsets/{vid}/pdf")
    def pdf(req: Request):
        path = studio.pdf_path(req.params["vid"])
        if not path.exists():
            raise HttpError(404, t("Not rendered yet"))
        return FileResponse(path, "application/pdf")

    @app.route("GET", "/api/subsets/{vid}/page/{n}")
    def page(req: Request):
        try:
            n = int(req.params["n"])
        except ValueError:
            raise HttpError(400, "bad page")
        path = studio.page_image(req.params["vid"], n)
        if path is None:
            raise HttpError(404, "no such page")
        return FileResponse(path, "image/png")

    @app.route("POST", "/api/subsets/{vid}/export")
    def export(req: Request):
        with render_lock(req.params["vid"]):
            return studio.export(req.params["vid"])

    # ---- a subset's versions ---------------------------------------------
    def number(req: Request) -> int:
        try:
            return int(req.params["n"])
        except ValueError:
            raise HttpError(400, "bad version")

    def versions_call(fn):
        try:
            return fn()
        except KeyError as e:
            raise HttpError(404, str(e).strip("'\""))
        except ValueError as e:
            raise HttpError(400, str(e))

    @app.route("GET", "/api/subsets/{vid}/versions")
    def subset_versions(req: Request):
        return versions_call(lambda: studio.subset_versions(req.params["vid"]))

    @app.route("POST", "/api/subsets/{vid}/versions")
    def commit_subset(req: Request):
        """Keep what the subset says now as its next version, with the user's note."""
        note = str(body(req).get("note") or "")[:300]
        return versions_call(lambda: studio.commit_subset(req.params["vid"], note))

    @app.route("PUT", "/api/subsets/{vid}/versions/{n}")
    def version_note(req: Request):
        note = str(body(req).get("note") or "")[:300]
        return versions_call(lambda: studio.set_version_note(req.params["vid"], number(req), note))

    @app.route("GET", "/api/subsets/{vid}/versions/{n}/compare")
    def compare_versions(req: Request):
        """From version n to `?to=<m>`, or to now."""
        to = (req.query.get("to") or [""])[0]
        try:
            to = int(to) if to else None
        except ValueError:
            raise HttpError(400, "bad version")
        return versions_call(lambda: studio.compare_versions(req.params["vid"], number(req), to))

    @app.route("GET", "/api/subsets/{vid}/versions/{n}/restore")
    def restore_impact(req: Request):
        """What going back to version n would change beyond the subset (shared entries, profile)."""
        return versions_call(lambda: studio.restore_impact(req.params["vid"], number(req)))

    @app.route("POST", "/api/subsets/{vid}/versions/{n}/restore")
    def restore_version(req: Request):
        return versions_call(lambda: studio.restore_version(req.params["vid"], number(req)))

    @app.route("POST", "/api/subsets/{vid}/versions/{n}/render")
    def render_version(req: Request):
        with render_lock(f"{req.params['vid']}@v{number(req)}"):
            return versions_call(lambda: studio.render_version(req.params["vid"], number(req)))

    @app.route("GET", "/api/subsets/{vid}/versions/{n}/pdf")
    def version_pdf(req: Request):
        path = studio.pdf_path(req.params["vid"], number(req))
        if not path.exists():
            raise HttpError(404, t("Not rendered yet"))
        return FileResponse(path, "application/pdf")

    @app.route("GET", "/api/subsets/{vid}/versions/{n}/page/{p}")
    def version_page(req: Request):
        try:
            p = int(req.params["p"])
        except ValueError:
            raise HttpError(400, "bad page")
        path = studio.page_image(req.params["vid"], p, number(req))
        if path is None:
            raise HttpError(404, "no such page")
        return FileResponse(path, "image/png")

    @app.route("POST", "/api/subsets/{vid}/versions/{n}/export")
    def export_version(req: Request):
        with render_lock(f"{req.params['vid']}@v{number(req)}"):
            return versions_call(lambda: studio.export(req.params["vid"], number(req)))

    # ---- chat (real sessions of the user's own coding agent) -------------
    def mode_list(agent: agents.Agent, data: dict) -> list:
        """The permission modes the picker offers: Claude Code's; Codex's as its approval policy and
        sandbox (core.drivers.CODEX_MODES, described here); an ACP agent's own ({id, label, desc})."""
        if agent.protocol == "claude":
            return MODES
        if agent.protocol == "codex":
            desc = {"plan": t("Read-only sandbox: Codex can look but not change anything"),
                    "default": t("Asks before running commands that aren't known to be safe"),
                    "acceptEdits": t("Edits and runs commands inside this folder; asks before going outside it"),
                    "auto": t("Codex's reviewer decides; asks only when something is risky")}
            return [{"id": m, "desc": desc[m]} for m in data.get("modes") or desc]
        return data.get("modes") or []

    @app.route("GET", "/api/claude")
    def claude_info(req: Request):
        """Models, effort levels, modes, commands and account, as the user's agent reports them
        (`?agent=codex`; the default is the agent new chats start on), and every agent with whether
        it is installed and signed in."""
        agent = agents.get((req.query.get("agent") or [default_agent()])[0])
        info = hub.info(agent.id)
        if req.query.get("refresh"):
            info.refresh()
        elif info.data is None and not info.loading and agent.installed():
            info.refresh_async(lambda: app.bus.publish("claude.info", {"agent": agent.id}))
        data = info.data or {}
        # the chat's last report wins, unless it names no window and the agent's own read does
        live, probed = chats.limits.get(agent.id) or {}, data.get("limits") or {}
        limits = live if live.get("windows") or not probed.get("windows") else probed
        return {**info.get(), "agent": agent.id, "agents": hub.listing(), "available": agent.installed(),
                "limits": limits, "modes": mode_list(agent, data),
                "defaults": (prefs.load().get("chat_defaults") if prefs else None)}

    @app.route("POST", "/api/agents/{aid}/login")
    def agent_login(req: Request):
        """`/login` in the chat, or the sign-in button on a signed-out reply: the agent's own sign-in in a terminal
        window of its own (the chat runs the agent in its machine mode, where `/login` doesn't exist)."""
        agent = agents.get(req.params["aid"])
        if agent.login_args is None:
            raise HttpError(409, t(agent.login) if agent.login else t("{tool} has no sign-in command", tool=agent.name))
        try:
            agents.open_login(agent)
        except FileNotFoundError:
            raise HttpError(404, t("The {cmd} command was not found", cmd=agent.exe))
        except OSError as e:
            raise HttpError(500, t("The terminal window could not be opened: {error}", error=str(e)))
        return {"ok": True}

    @app.route("PUT", "/api/chat-defaults")
    def set_chat_defaults(req: Request):
        """What a new chat starts with: the last agent / model / effort / mode picked in this app. Kept in
        the app's own prefs (not the page's storage, which a new port would lose) and never in the agent's
        settings: null for a field means "follow the agent's own setting"."""
        b = body(req)
        f = chat_fields({k: v for k, v in b.items() if k in ("model", "effort", "mode", "agent")})
        old = (prefs.load().get("chat_defaults") if prefs else None) or {}
        saved = {"model": f.get("model_choice"), "effort": f.get("effort"), "mode": f.get("mode"),
                 "agent": f.get("agent") if "agent" in b else old.get("agent")}   # a model pick leaves the agent as it was
        # each agent keeps its own last picks, so switching to another agent and back restores them
        saved["by_agent"] = {**(old.get("by_agent") or {}),
                             saved["agent"] or default_agent(): {k: saved[k] for k in ("model", "effort", "mode")}}
        if prefs:
            prefs.save(chat_defaults=saved)
        return {"defaults": saved}

    @app.route("GET", "/api/chats")
    def list_chats(req: Request):
        return {"chats": chats.store.list(), "running": chats.running(), "waiting": chats.waiting(),
                "available": chats.available(default_agent())}

    @app.route("GET", "/api/chats/search")
    def search_chats(req: Request):
        """The chats something was said in: {id: the line it was said in}."""
        return {"found": chats.store.search((req.query.get("q") or [""])[0])}

    def chat_fields(b: dict, agent: str | None = None) -> dict:
        """`agent`: the chat's agent, whose own effort levels and modes are the valid ones."""
        fields = {}
        agent = b.get("agent") or agent or default_agent()
        if "model" in b:
            if not valid_model(b["model"]):
                raise HttpError(400, t("Unknown model: {name}", name=b["model"]))
            fields["model_choice"] = b["model"] or None
        if "effort" in b:
            if not valid_effort(b["effort"], agent):
                raise HttpError(400, t("Unknown effort level: {name}", name=b["effort"]))
            fields["effort"] = b["effort"] or None
        if "mode" in b:
            if not valid_mode(b["mode"], agent):
                raise HttpError(400, t("Unknown permission mode: {name}", name=b["mode"]))
            fields["mode"] = b["mode"] or None
        if "agent" in b:
            if not agents.valid(b["agent"]):
                raise HttpError(400, t("Unknown agent: {name}", name=b["agent"]))
            fields["agent"] = b["agent"] or None
        if "title" in b:
            title = " ".join(str(b["title"] or "").split())[:200]
            if not title:
                raise HttpError(400, t("The title can't be empty"))
            fields["title"] = title
        return fields

    @app.route("POST", "/api/chats")
    def new_chat(req: Request):
        return chats.store.create(**chat_fields(body(req)))

    @app.route("PUT", "/api/chats/{cid}")
    def update_chat(req: Request):
        cid = req.params["cid"]
        before = chats.store.meta(cid)
        if before is None:
            raise HttpError(404, t("Chat not found"))
        fields = chat_fields(body(req), before.get("agent"))
        if "agent" in fields and agents.get(fields["agent"]).id != agents.get(before.get("agent") or default_agent()).id \
                and (before.get("session_id") or before.get("fork") or chats.store.messages(cid)):
            # the conversation lives in the agent it ran on; another agent can't pick it up
            raise HttpError(409, t("This chat already talks to {name}; start a new chat for another agent",
                                   name=agents.get(before.get("agent")).name))
        if "agent" in fields and fields["agent"] != before.get("agent"):   # another agent's model / mode mean nothing here
            fields.update(model_choice=None, effort=None, mode=None)
        meta = chats.store.update_meta(cid, touch=False, **fields) if fields else before
        # a reply in progress follows the new model / mode too, like switching in Claude Code mid-turn
        chats.set_live(cid, model=fields["model_choice"] or "" if "model_choice" in fields else None,
                       mode=(fields["mode"] or info_mode(meta)) if "mode" in fields else None)
        return meta

    def info_mode(meta: dict) -> str:
        return str((hub.info(meta.get("agent") or default_agent()).data or {}).get("permission_mode") or "default")

    @app.route("GET", "/api/chats/{cid}/context")
    def chat_context(req: Request):
        """What fills the chat's context, counted now. Nothing is sent to the chat."""
        try:
            return {"context": chats.context_usage(req.params["cid"])}
        except KeyError:
            raise HttpError(404, t("Chat not found"))
        except (RuntimeError, OSError) as e:
            raise HttpError(502, str(e))

    @app.route("GET", "/api/chats/{cid}")
    def get_chat(req: Request):
        meta = chats.store.meta(req.params["cid"])
        if meta is None:
            raise HttpError(404, t("Chat not found"))
        return {"chat": meta, "messages": chats.store.messages(meta["id"]), "running": chats.busy(meta["id"]),
                "live": chats.live(meta["id"]), "available": chats.available(meta.get("agent") or default_agent())}

    def in_agent(cid: str, operation: str) -> tuple[dict, str | None]:
        """Archive / unarchive / delete the chat's session in the agent first: on failure the window's copy stays."""
        chat = chats.store.meta(cid)
        if chat is None:
            raise HttpError(404, t("Chat not found"))
        if chats.busy(cid):
            raise HttpError(409, t("This chat is still replying"))
        try:
            return chat, session_lifecycle.operate(chat, operation, (chats.workspace(chat) or chats).cwd)
        except (RuntimeError, OSError) as e:
            raise HttpError(409, str(e))

    @app.route("DELETE", "/api/chats/{cid}")
    def delete_chat(req: Request):
        _, note = in_agent(req.params["cid"], "delete")
        chats.store.delete(req.params["cid"])
        return {"chats": chats.store.list(), "note": note}

    @app.route("POST", "/api/chats/{cid}/archive")
    def archive_chat(req: Request):
        cid = req.params["cid"]
        restore = bool((chats.store.meta(cid) or {}).get("archived"))
        in_agent(cid, "unarchive" if restore else "archive")
        chats.store.update_meta(cid, archived=not restore)
        return {"chats": chats.store.list(), "chat": chats.store.meta(cid)}

    @app.route("POST", "/api/chats/{cid}/answer")
    def answer(req: Request):
        """The user's answer to a permission card, one of Claude's questions, or its plan."""
        b = body(req)
        try:
            return {"ask": chats.answer(req.params["cid"], str(b.get("request_id") or ""), b)}
        except KeyError:
            raise HttpError(409, t("This request has already ended"))

    def cut_point(cid: str, req: Request, verb: str) -> tuple[dict, list, int, dict | None]:
        """Where a fork / rewind starts: just before user message `index`, as the agent's resume point."""
        meta = chats.store.meta(cid)
        if meta is None:
            raise HttpError(404, t("Chat not found"))
        msgs = chats.store.messages(cid)
        try:
            index = int(body(req).get("index"))
        except (TypeError, ValueError):
            raise HttpError(400, t("index must be a number"))
        if not 0 <= index < len(msgs) or msgs[index].get("role") != "user":
            raise HttpError(400, t("You can only {action} from a message you sent", action=verb))
        before = msgs[:index]
        at = next((m.get("uuid") for m in reversed(before) if m.get("role") == "assistant"), None)
        if before and not at:
            raise HttpError(409, t("This chat was recorded by an older version, so it can't {action} from the middle; start from the first message", action=verb))
        agent = agents.get(meta.get("agent"))
        if before and not agent.fork:
            raise HttpError(409, t("{name} can't go back to the middle of a chat; you can only start again from the first message",
                                   name=agent.name))
        # a chat that was itself forked and has not replied since still points at its source session
        sid = meta.get("session_id") or (meta.get("fork") or {}).get("session_id")
        return meta, msgs, index, ({"session_id": sid, "at": at} if before and sid else None)

    @app.route("POST", "/api/chats/{cid}/fork")
    def fork(req: Request):
        """A new chat that continues from just before message `index` (that message can be rewritten)."""
        meta, msgs, index, point = cut_point(req.params["cid"], req, t("fork"))
        new = chats.store.create(title=t("{title} (fork)", title=meta.get("title") or t("Chat")), model_choice=meta.get("model_choice"),
                                 effort=meta.get("effort"), mode=meta.get("mode"), tasks=None, fork=point,
                                 workspace=meta.get("workspace"), agent=meta.get("agent"))
        chats.store.save_messages(new["id"], msgs[:index])
        return {"chat": new, "text": msgs[index].get("text") or "", "files": msgs[index].get("files") or []}

    @app.route("POST", "/api/chats/{cid}/rewind")
    def rewind(req: Request):
        """Go back to just before message `index` in this same chat; later messages are dropped.
        The agent continues from that point (Claude Code: `--fork-session --resume-session-at`, Codex: `thread/fork`)."""
        cid = req.params["cid"]
        if chats.busy(cid):
            raise HttpError(409, t("This chat is still replying; stop it before rewinding"))
        if (chats.store.meta(cid) or {}).get("archived"):
            raise HttpError(409, t("Restore this chat before rewinding it."))
        meta, msgs, index, point = cut_point(cid, req, t("rewind"))
        chats.store.save_messages(cid, msgs[:index])
        chat = chats.store.update_meta(cid, session_id=None, fork=point, tasks=None, context=None)
        return {"chat": chat, "text": msgs[index].get("text") or "", "files": msgs[index].get("files") or [],
                "dropped": len(msgs) - index}

    @app.route("DELETE", "/api/chats/{cid}/queue/{qid}")
    def unqueue(req: Request):
        return {"ok": chats.unqueue(req.params["cid"], req.params["qid"])}

    @app.route("GET", "/api/chats/{cid}/file")
    def chat_file(req: Request):
        """An attachment of this chat (for thumbnails) — only paths recorded in its messages."""
        cid = req.params["cid"]
        want = (req.query.get("path") or [""])[0]
        recorded = {f.get("path") for m in chats.store.messages(cid) for f in m.get("files") or []}
        live = chats.live(cid) or {}
        recorded |= {f.get("path") for q in live.get("queue") or [] for f in q["msg"].get("files") or []}
        path = Path(want)
        if want not in recorded or not path.is_file():
            raise HttpError(404, t("No such attachment"))
        return FileResponse(path)

    def attachments(cid: str, items: list) -> tuple[list[dict], list[dict]]:
        """Pasted / dropped files (data URLs) are saved next to the chat; picked files keep their path.
        Images up to 5 MB go to Claude inline; everything else is referenced by path for it to read."""
        images, files = [], []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            name = str(it.get("name") or "file")
            if it.get("data"):
                head, _, b64 = str(it["data"]).partition(",")
                mime = head.removeprefix("data:").split(";")[0] or "application/octet-stream"
                try:
                    raw = base64.b64decode(b64, validate=False)
                except ValueError:
                    raise HttpError(400, t("Can't read the attachment {name}", name=name))
                if len(raw) > 30 * 1024 * 1024:
                    raise HttpError(413, t("The attachment {name} is over 30 MB", name=name))
                path = chats.store.save_file(cid, name, raw)
            elif it.get("path"):
                path = Path(str(it["path"]))
                if not path.is_file():
                    raise HttpError(400, t("File not found: {path}", path=path))
                mime = guess_type(path.name) or "application/octet-stream"
            else:
                continue
            is_image = mime in IMAGE_TYPES and path.stat().st_size <= 5 * 1024 * 1024
            if is_image:
                images.append({"path": str(path), "media_type": mime})
            files.append({"name": name, "path": str(path).replace("\\", "/"), "image": is_image})
        return images, files

    # ---- the skill catalog: how well the user really has each skill (resume/skills.py) ----
    @app.route("PUT", "/api/skills/level")
    def skill_level(req: Request):
        b = body(req)
        name, level = str(b.get("name") or "").strip(), str(b.get("level") or "")
        if not name:
            raise HttpError(400, t("Missing skill name"))
        try:
            return studio.set_skill_level(name, level, b.get("why") if isinstance(b.get("why"), str) else None)
        except ValueError as e:
            raise HttpError(400, str(e))

    @app.route("POST", "/api/diag/scroll")
    def diag_scroll(req: Request):
        """One scroll gesture over a floating panel, measured by the page (web/ui.js ScrollProbe): timings only.
        Kept in resume-studio-data/diag/scroll.jsonl, the last 200, to judge scrolling from the real window."""
        b = body(req)
        line = json.dumps(b, ensure_ascii=False)[:20000]
        path = studio.store.state_dir / "diag" / "scroll.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            old = path.read_text(encoding="utf-8").splitlines()[-199:]
        except OSError:
            old = []
        path.write_text("\n".join([*old, line]) + "\n", encoding="utf-8")
        return {"ok": True}

    @app.route("POST", "/api/skills/use")
    def skill_use(req: Request):
        """{name, entry, on}: name the skill in that entry's tech, or take it out."""
        b = body(req)
        name, entry = str(b.get("name") or "").strip(), str(b.get("entry") or "")
        if not name or not entry:
            raise HttpError(400, t("Missing skill name"))
        try:
            return studio.use_skill(name, entry, bool(b.get("on")))
        except KeyError as e:
            raise HttpError(404, str(e.args[0] if e.args else e))

    @app.route("POST", "/api/skills/show")
    def skill_show(req: Request):
        """{name, subset, on}: show the skill on that subset's skills lines, or hide it there."""
        b = body(req)
        name, sub = str(b.get("name") or "").strip(), str(b.get("subset") or "")
        if not name or not sub:
            raise HttpError(400, t("Missing skill name"))
        try:
            return studio.show_skill(name, sub, bool(b.get("on")))
        except KeyError as e:
            raise HttpError(404, str(e.args[0] if e.args else e))

    @app.route("POST", "/api/skills/settle")
    def skill_settle(req: Request):
        """Accept or dismiss the AI's readings: `names` (all pending when empty), `accept`."""
        b = body(req)
        return studio.settle_skills([str(n) for n in b.get("names") or []], bool(b.get("accept")))

    # ---- evidence: has a project changed since Claude last read it? ---------
    @app.route("GET", "/api/evidence")
    def evidence_status(req: Request):
        doc, _ = studio.store.load()
        return {"status": tracker.status(doc.get("entries") or [], force=bool(req.query.get("force")))}

    @app.route("POST", "/api/evidence/{eid}/synced")
    def evidence_synced(req: Request):
        """The user says the entry already reflects the project as it is now."""
        doc, _ = studio.store.load()
        entry = model.get_item(doc, "entry", req.params["eid"])
        if entry is None:
            raise HttpError(404, t("Entry not found"))
        tracker.mark_synced(str(entry.get("id")), [str(p) for p in entry.get("evidence") or []])
        return {"status": tracker.status([entry], force=True)}

    @app.route("POST", "/api/evidence/{eid}/unsync")
    def evidence_unsync(req: Request):
        """The user undid the AI's update from the project: the progress counts as not taken in yet."""
        doc, _ = studio.store.load()
        entry = model.get_item(doc, "entry", req.params["eid"])
        if entry is None:
            raise HttpError(404, t("Entry not found"))
        tracker.unsync(str(entry.get("id")))
        app.bus.publish("evidence", {"entries": [str(entry.get("id"))]})
        return {"status": tracker.status([entry], force=True)}

    def subset_entries(doc, subset) -> list:
        if subset is None:
            return []
        if model.is_all(subset):
            return list(doc.get("entries") or [])
        by_id = {str(e.get("id")): e for e in doc.get("entries") or []}
        return [by_id[str(i)] for i in subset.get("entries") or [] if str(i) in by_id]

    def off_range(subset_id: str, lang: str) -> tuple[list[dict], list[dict]]:
        """The bullets out of the subset's length range (model.bullet_range), too long or too short, and the lines
        under a title out of order (service.meta_report: the subtitle and tech line among them)."""
        with render_lock(f"{subset_id}@{lang}"):
            r = studio.render(subset_id, lang=lang, pdf=False)
        if not r["ok"]:
            raise HttpError(409, t("Rendering failed; see the error above the preview first"))
        return studio.bullet_report(r, short=True), studio.meta_report(r)

    ACTIONS = ("polish", "rewrite", "translate", "fit", "sync", "mock", "probe", "answer", "batch_translate", "batch_fit", "batch_sync",
               "skills", "iv_predict", "iv_probe", "iv_answer", "iv_mock", "iv_review")
    IV_ACTIONS = ("iv_predict", "iv_probe", "iv_answer", "iv_mock", "iv_review")
    ONE_ENTRY = ("polish", "rewrite", "translate", "fit", "sync", "mock", "probe", "answer")

    def chat_title(action: str, entry: str, subset: Any, target: str, lang: str) -> str:
        """The name of a chat an editor button starts: what it is about, then what it does."""
        sub = (model.tr((subset or {}).get("label"), lang) or t("All entries")) if not model.is_all(subset) else t("All entries")
        to = prompts.lang_name(target) if target else ""
        names = {
            "polish": lambda: t("{entry}: polish", entry=entry),
            "rewrite": lambda: t("{entry}: rewrite in every language", entry=entry),
            "translate": lambda: t("{entry}: into {lang}", entry=entry, lang=to),
            "fit": lambda: t("{entry}: adjust bullet length", entry=entry),
            "sync": lambda: t("{entry}: update from the project", entry=entry),
            "mock": lambda: t("{entry}: mock interview", entry=entry),
            "probe": lambda: t("{entry}: follow-up questions", entry=entry),
            "answer": lambda: t("{entry}: answer a question", entry=entry),
            "batch_translate": lambda: t("{subset}: all into {lang}", subset=sub, lang=to),
            "batch_fit": lambda: t("{subset}: adjust bullet length", subset=sub),
            "batch_sync": lambda: t("Every changed project: update"),
            "skills": lambda: t("Skill levels: read the fact layer"),
            "iv_predict": lambda: t("{interview}: predict the questions", interview=entry),
            "iv_probe": lambda: t("{interview}: follow-up questions", interview=entry),
            "iv_answer": lambda: t("{interview}: answer a question", interview=entry),
            "iv_mock": lambda: t("{interview}: mock interview", interview=entry),
            "iv_review": lambda: t("{interview}: review a round", interview=entry),
        }
        return names[action]() if action in names else ""

    @app.route("POST", "/api/chats/{cid}/send")
    def send(req: Request):
        """A chat message: typed by the user, or one of the editor's buttons (`action`)."""
        b = body(req)
        cid = req.params["cid"]
        doc, _ = studio.store.load()
        data_path = str(studio.store.path)
        subset = model.get_subset(doc, b.get("subset_id")) if b.get("subset_id") else None
        vid = str((subset or {}).get("id") or model.ALL_ID)
        vlang = str((subset or {}).get("lang") or "en")
        langs = [str(l) for l in (doc.get("settings") or {}).get("languages") or ["en"]]
        entry = model.get_item(doc, "entry", b.get("entry_id")) if b.get("entry_id") else None
        action = "polish" if b.get("polish") else b.get("action")
        if action and action not in ACTIONS:
            raise HttpError(400, f"unknown action {action}")
        if action in ONE_ENTRY and entry is None:
            raise HttpError(404, t("Entry not found"))
        lang = str(b.get("lang") or vlang)
        # the bullet length range named in every writing rule: this subset's Layout setting
        prompts.RANGE.set(model.bullet_range(((subset or model.get_subset(doc, vid)) or {}).get("layout")))
        name = lambda e: model.tr(e.get("title"), lang) or model.tr(e.get("title"), "en") or t("this entry")  # noqa: E731
        instruction = str(b.get("text") or "")
        involved = [entry] if entry is not None else []
        # asked from the Interviews workspace: the interview it is for (docs/INTERVIEW.md)
        iv, iv_info = None, {}
        if b.get("interview_id") and getattr(studio, "interviews", None) is not None:
            try:
                iv = studio.interviews.get(str(b["interview_id"]))
            except KeyError as e:
                raise HttpError(404, str(e).strip("'\""))
            iv_info = {**studio.interview_info(iv), "app": iv.get("app") or "", "data": data_path}
        if action in IV_ACTIONS and iv is None:
            raise HttpError(404, t("No interview “{ref}”", ref=str(b.get("interview_id") or "")))
        iv_name = ((f"{iv_info.get('company') or ''} / {iv_info.get('role') or ''}" if iv_info.get("app") else t("General preparation"))
                   if iv is not None else "")
        q = None            # the interview question a probe / answer is about
        synced: list = []   # entries whose evidence baseline moves forward when the turn succeeds
        review = None       # (ids, notes) the AI read for the skill levels, marked read when the turn succeeds

        if action == "polish":
            text = prompts.polish_message(name(entry), instruction, lang, vid, data_path)
            synced = [entry]
        elif action == "rewrite":
            # every language at once, from the whole project; what changed since the last read goes along as a pointer
            st = tracker.status([entry], force=True).get(str(entry.get("id")))
            rows = [r for r in (st or {}).get("paths", []) if r["state"] == "changed"]
            text = prompts.rewrite_message(name(entry), langs, vid, data_path, instruction,
                                           "\n".join(evidence.describe(r) for r in rows))
            synced = [entry]
        elif action == "translate":
            target = str(b.get("target") or "")
            if target not in langs:
                raise HttpError(400, t("{lang} isn't one of this file's resume languages", lang=target or "?"))
            text = prompts.translate_message(name(entry), target, [x for x in langs if x != target], vid, data_path, instruction)
        elif action == "fit":
            untranslated = set(model.missing_text(entry, lang).get("bullets", []))   # shown in the other language
            bullets, metas = off_range(vid, lang)
            mine = [x for x in bullets if x["id"] == str(entry.get("id")) and x["index"] not in untranslated]
            lines = [x for x in metas if x["id"] == str(entry.get("id"))]
            if not mine and not lines:
                raise HttpError(409, t("Every bullet of this entry is already within the length range in the current preview"))
            text = prompts.fit_message(name(entry), lang, vid, data_path, mine, lines)
        elif action == "sync":
            st = tracker.status([entry], force=True).get(str(entry.get("id")))
            rows = [r for r in (st or {}).get("paths", []) if r["state"] in ("changed", "new")]
            if not rows:
                raise HttpError(409, t("This project hasn't changed since the last sync"))
            text = prompts.sync_message(name(entry), "\n".join(evidence.describe(r) if r["state"] == "changed"
                                                               else "- " + t("{path} (not read yet, please go through all of it)", path=r["path"])
                                                               for r in rows), langs, vid, data_path)
            synced = [entry]
        elif action == "mock":
            text = prompts.mock_message(name(entry), lang, instruction) + (iv_prompts.for_role(iv_info) if iv else "")
        elif action in ("probe", "answer"):
            path = b.get("path")
            q = model.interview_question(entry, path) if isinstance(path, list) else None
            if q is None:
                raise HttpError(404, t("That question isn't there any more"))
            msg = prompts.probe_message if action == "probe" else prompts.answer_message
            text = msg(name(entry), str(q.get("q") or "").strip(), model.interview_path(path), lang, instruction) \
                + (iv_prompts.for_role(iv_info) if iv else "")
        elif action == "iv_predict":
            sid = iv_info.get("subset") or ""
            pool = subset_entries(doc, model.get_subset(doc, sid)) if sid and model.get_subset(doc, sid) else list(doc.get("entries") or [])
            involved = pool
            text = iv_prompts.predict_message(iv["id"], iv_info, [f"{name(e)} ({e.get('id')})" for e in pool], instruction)
        elif action == "iv_mock":
            sid = iv_info.get("subset") or ""
            pool = subset_entries(doc, model.get_subset(doc, sid)) if sid and model.get_subset(doc, sid) else list(doc.get("entries") or [])
            involved = pool
            scope = str(b.get("scope") or "todo")
            if scope not in iv_prompts.MOCK_SCOPES:
                raise HttpError(400, f"unknown scope {scope}")
            try:
                n = max(1, min(20, int(b.get("count") or 6)))
            except (TypeError, ValueError):
                raise HttpError(400, "count must be a number")
            text = iv_prompts.mock_message(iv["id"], iv_info, n, scope, [f"{name(e)} ({e.get('id')})" for e in pool], instruction)
        elif action == "iv_review":
            try:
                rec = next(x for x in iv.get("sessions") or [] if x.get("id") == str(b.get("session_id") or ""))
            except StopIteration:
                raise HttpError(404, t("No record “{ref}”", ref=str(b.get("session_id") or "")))
            if rec.get("kind") != "real":
                raise HttpError(400, t("Only the record of a real round is reviewed"))
            text = iv_prompts.review_message(iv["id"], iv_info, rec, instruction)
        elif action in ("iv_probe", "iv_answer"):
            path = b.get("path")
            try:
                q = iv_store.node(iv["questions"], path)
            except (KeyError, ValueError):
                raise HttpError(404, t("That question isn't there any more"))
            number = ".".join(str(int(i)) for i in path)
            msg = iv_prompts.probe_message if action == "iv_probe" else iv_prompts.answer_message
            text = msg(iv["id"], iv_info, str(q.get("q") or "").strip(), number, instruction)
        elif action == "batch_translate":
            target = str(b.get("target") or "")
            if target not in langs:
                raise HttpError(400, t("{lang} isn't one of this file's resume languages", lang=target or "?"))
            involved = [e for e in subset_entries(doc, subset) if model.missing_text(e, target)]
            if not involved:
                raise HttpError(409, t("Every entry in the current subset already has {lang}", lang=prompts.lang_name(target)))
            text = prompts.batch_message("translate", subset, data_path, [name(e) for e in involved], target,
                                         [x for x in langs if x != target])
        elif action == "batch_fit":
            ids = []
            bullets, metas = off_range(vid, vlang)
            for x in bullets + metas:
                if x["id"] not in ids:
                    ids.append(x["id"])
            involved = [model.get_item(doc, "entry", i) for i in ids]
            if not involved:
                raise HttpError(409, t("Every bullet in the current preview is already within the length range"))
            text = prompts.batch_message("fit", subset, data_path, [name(e) for e in involved])
        elif action == "batch_sync":
            st = tracker.status(doc.get("entries") or [], force=True)
            involved = [e for e in doc.get("entries") or [] if (st.get(str(e.get("id"))) or {}).get("state") == "changed"]
            if not involved:
                raise HttpError(409, t("No project has changed since the last sync"))
            parts = []
            for e in involved:
                rows = [r for r in st[str(e.get("id"))]["paths"] if r["state"] == "changed"]
                parts.append(f"## {name(e)}\n" + "\n".join(evidence.describe(r) for r in rows))
            text = prompts.batch_sync_message(parts, langs, vid, data_path)
            synced = involved
        elif action == "skills":
            ids = studio.skills_review(doc) if not b.get("all") else list(studio._notes(doc))
            if not ids:
                raise HttpError(409, t("No fact layer has changed since the AI last read it for the skill levels"))
            notes_now = studio._notes(doc)
            names = [t("Profile") if i == "profile" else name(model.get_item(doc, "entry", i)) for i in ids]
            text = prompts.skills_message(names, data_path)
            involved = [e for e in (model.get_item(doc, "entry", i) for i in ids) if e is not None]
            review = (ids, notes_now)
        else:
            text = instruction.strip()
            if not text and not b.get("attachments"):
                raise HttpError(400, t("The message is empty"))

        # a chat a button starts is named for what the button does, never after the start of its long prompt
        # (2026-11-08); a typed first message names its chat by its own start (core/chat.py)
        if action in IV_ACTIONS:
            title = chat_title(action, iv_name, subset, "", lang)
        elif action:
            title = chat_title(action, name(entry) if entry is not None else "", subset, str(b.get("target") or ""), lang)
        else:
            title = str(b.get("title") or "")

        add_dirs = []
        for e in involved:  # let Claude read the involved entries' evidence folders
            for p in e.get("evidence") or []:
                path = Path(str(p))
                add_dirs.append(str(path.parent if path.is_file() else path))
        roots = [str(p) for p in (doc.get("settings") or {}).get("project_roots") or []]
        # what the window shows (the workspace and the company / platform / page open there), one line
        screen = " ".join(str(b.get("screen") or "").split())[:300]
        # the Resume workspace has no screen line of its own (the subset is the page): say so, or a question about
        # a word on the page was taken for one about a codebase (2026-12-17)
        context = prompts.ui_context(data_path, subset, entry, roots, screen, resume_on_screen=b.get("ws") == "resume")
        targets = [(str(e.get("id")), [str(p) for p in e.get("evidence") or []]) for e in synced]

        def done(ok: bool) -> None:
            if ok:
                for eid, paths in targets:
                    tracker.mark_synced(eid, paths)
                if targets:
                    app.bus.publish("evidence", {"entries": [eid for eid, _ in targets]})
                if review:
                    studio.mark_skills_reviewed(*review)
                    app.bus.publish("skills", {})

        # a button's message shows like a slash command: what it is about and what the user added, never the prompt
        # behind it (2026-12-17: someone who clicked a button has said what they want; how the prompt words it is of no use to them)
        # a message the window sends by itself (a check sending work back) may show less than it says to the agent
        shown = (str(b.get("shown") or "").strip() or text) if action is None else text
        if action:
            if action in IV_ACTIONS:
                subject = iv_name
            elif entry is not None:
                subject = name(entry)
            elif action.startswith("batch_"):
                subject = model.tr((subset or {}).get("label"), lang) or ""
            else:
                subject = ""
            subject = f"“{subject}”" if subject else ""
            if action in ("translate", "batch_translate") and b.get("target"):
                subject = (subject + " → " + prompts.lang_name(str(b["target"]))).strip()
            if q is not None:
                subject += " · " + " ".join(str(q.get("q") or "").split())[:80]
            shown = ": ".join(p for p in (subject, instruction.strip()) if p)
        images, files = attachments(cid, b.get("attachments") or [])
        prompt = text
        others = [f for f in files if not f["image"]]
        if others:   # Claude reads these itself (Read handles PDFs, docs, code…)
            prompt += prompts.attachments_note([f["path"] for f in others])
        try:
            r = chats.send(cid, prompt, context=context, add_dirs=add_dirs, on_done=done if targets or review else None,
                           meta={"action": action, "polish": action == "polish", "entry_id": b.get("entry_id"),
                                 "entries": [str(e.get("id")) for e in involved]},
                           images=images, files=files, shown=shown, title=title)
        except KeyError:
            raise HttpError(404, t("Chat not found"))
        except RuntimeError as e:
            raise HttpError(409, str(e))
        # `text`: what the agent got; `shown`: what the chat shows
        return {"ok": True, "text": text, "shown": shown, "files": files, **r}

    @app.route("POST", "/api/chats/{cid}/cancel")
    def cancel(req: Request):
        chats.cancel(req.params["cid"])
        return {"ok": True}
