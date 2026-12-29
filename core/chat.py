"""Real agent conversations behind a UI: Claude Code, Codex, Qwen Code, Pi, DeepSeek Harness…

Each chat is one session of the user's own coding agent (core/agents.py), picked per chat.
A reply runs the agent's command line in its machine mode, the same channel its own SDK or
editor integration uses (core/drivers.py), so the UI gets what the terminal has:
  - permission prompts come to the UI as cards (allow / deny / always allow), instead of
    being silently refused;
  - the agent's multiple-choice questions and plan approval;
  - stop = a real interrupt, the session stays consistent;
  - images in the message, model / effort / permission mode per chat;
  - messages typed while the agent works are queued and sent after the current reply;
  - context-window use and the plan's usage limits;
  - fork a chat from any earlier message (where the agent can).
Later turns resume the agent's session, so the history lives in the agent itself.

What we deliberately do NOT do (lessons from an earlier app that felt stiff):
  - no `--bare`, no `--system-prompt`: the user's CLAUDE.md / AGENTS.md, skills, memory and
    settings load exactly like in their terminal;
  - no forced reply language: the agent answers in whatever language the user writes.
The only addition is a short note telling the agent what the user is looking at in the UI.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import agents, naming, netcheck
from .claude_info import EFFORTS, valid_model_id
from .events import EventBus
from .i18n import t
from core.atomic import replace as atomic_replace

# default titles a chat may still carry from older versions: still replaced by the first message
UNTITLED = ("新对话", "New chat")

# Pre-approved so the usual work (reading, rendering, git status) never stops for a card.
# Edits are not listed: the permission mode decides them, like in the terminal.
DEFAULT_TOOLS = [
    "Read", "Glob", "Grep", "Skill", "WebFetch", "WebSearch",
    "Bash(python *)", "Bash(git status*)", "Bash(git diff*)", "Bash(git log*)",
]

# Permission modes the picker offers (None = whatever the user's Claude Code settings say).
MODES = ["default", "acceptEdits", "plan", "auto"]
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}

# Agents on Windows run commands in Windows PowerShell, which pipes text into a program as ASCII: Codex sent a
# company's Chinese name as ?????????? that way, and it was saved. The scripts refuse such text; this says why first.
GUARD_NOTE = ("## Resume Studio's own code is read-only\n"
              "The app in {root} (its scripts, web interface, tests, SKILL.md) is not yours to change, whatever the "
              "request: edits and writes to it are refused. You work on the user's data (the data file, "
              "resume-studio-data, the tracker through its commands). When a request seems to need a change to the "
              "app (a track that matches wrongly, a page that shows something wrong), change the data that drives "
              "it, or tell the user what you found and leave the app as it is.")

WINDOWS_TEXT_NOTE = """\
## Sending text with Chinese (or any non-ASCII letter) on Windows

Windows PowerShell hands text piped into a program (`@'...'@ | python ...`, `Get-Content x | python ...`) to it as
ASCII: every Chinese letter arrives as "?". Where a command takes `--stdin`, run it with a bash heredoc
(`<<'EOF'`), or write the text to a UTF-8 file in the system's temp folder and pass `--file <path>` instead.
Arguments (`--why "..."`, `--note "..."`) arrive intact. The scripts refuse text whose letters turned into "?";
send it again one of these ways.
"""


def valid_model(value: Any) -> bool:
    return value is None or valid_model_id(value)


_WORD = re.compile(r"^[A-Za-z][\w\-]{0,40}$")


def valid_effort(value: Any, agent: Any = None) -> bool:
    """Claude Code's levels; another agent's own (Pi's `minimal`, Codex's `none`…) are one plain word."""
    if value is None:
        return True
    if agents.get(agent).protocol == "claude":
        return value in EFFORTS
    return isinstance(value, str) and bool(_WORD.match(value))


def valid_mode(value: Any, agent: Any = None) -> bool:
    """Claude Code's modes; an ACP agent's own mode ids (`auto-edit`, `yolo`…) are one plain word."""
    if value is None:
        return True
    if agents.get(agent).protocol in ("claude", "codex"):
        return value in MODES
    return isinstance(value, str) and bool(_WORD.match(value))


def _now() -> float:
    return round(time.time(), 3)


class ChatStore:
    """Display copies of conversations, kept next to the user's data (resume-studio-data/chats)."""

    def __init__(self, root: Path):
        self.root = root
        self.lock = threading.RLock()

    def _index_path(self) -> Path:
        return self.root / "index.json"

    def list(self) -> list[dict]:
        with self.lock:
            try:
                items = json.loads(self._index_path().read_text(encoding="utf-8"))
            except (OSError, ValueError):
                items = []
            return sorted(items, key=lambda c: c.get("updated", 0), reverse=True)

    def _write_index(self, items: list[dict]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self._index_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
        atomic_replace(tmp, self._index_path())

    def meta(self, chat_id: str) -> dict | None:
        return next((c for c in self.list() if c["id"] == chat_id), None)

    def create(self, title: str | None = None, **fields: Any) -> dict:
        with self.lock:
            items = self.list()
            chat = {"id": uuid.uuid4().hex[:10], "title": title or t("New chat"), "session_id": None,
                    "model_choice": None, "effort": None, "mode": None,
                    "created": _now(), "updated": _now(), **fields}
            items.append(chat)
            self._write_index(items)
            self.save_messages(chat["id"], [])
            return chat

    def update_meta(self, chat_id: str, touch: bool = True, **fields: Any) -> dict | None:
        with self.lock:
            items = self.list()
            for c in items:
                if c["id"] == chat_id:
                    c.update(fields)
                    if touch:
                        c["updated"] = _now()
                    self._write_index(items)
                    return c
            return None

    def delete(self, chat_id: str) -> None:
        with self.lock:
            self._write_index([c for c in self.list() if c["id"] != chat_id])
            for p in (self.root / f"{chat_id}.json", self.root / f"{chat_id}.context.md"):
                try:
                    p.unlink()
                except OSError:
                    pass
            shutil.rmtree(self.files_dir(chat_id), ignore_errors=True)

    def messages(self, chat_id: str) -> list[dict]:
        try:
            msgs = json.loads((self.root / f"{chat_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        # chats saved before browser commands were kept as steps: work them out from the command shown
        for m in msgs:
            for b in m.get("blocks") or []:
                if b.get("type") == "tool" and b.get("name") in ("Bash", "PowerShell") and "browser.py" in str(b.get("hint") or "") \
                        and not isinstance((b.get("input") or {}).get("browser"), list):
                    step = _browser_step(str(b["hint"]))
                    if step:
                        b["input"] = {**(b.get("input") or {}), "browser": step}
        return msgs

    def search(self, text: str) -> dict[str, str]:
        """{chat id: the piece of a message, the user's or a reply's, that has `text` in it}."""
        q = " ".join(text.split()).lower()
        found: dict[str, str] = {}
        if not q:
            return found
        for c in self.list():
            for m in self.messages(c["id"]):
                said = " ".join([str(m.get("text") or ""), *(str(b.get("text") or "") for b in m.get("blocks") or [] if b.get("type") == "text")])
                said = " ".join(said.split())
                at = said.lower().find(q)
                if at >= 0:
                    start, end = max(0, at - 16), at + len(q) + 40
                    found[c["id"]] = ("…" if start else "") + said[start:end] + ("…" if end < len(said) else "")
                    break
        return found

    def save_messages(self, chat_id: str, msgs: list[dict]) -> None:
        with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self.root / f"{chat_id}.json"
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(msgs, ensure_ascii=False), encoding="utf-8")
            atomic_replace(tmp, path)

    def append(self, chat_id: str, msg: dict) -> None:
        with self.lock:
            msgs = self.messages(chat_id)
            msgs.append(msg)
            self.save_messages(chat_id, msgs)

    # ---- attachments: pasted / dropped files are kept next to the chat --------
    def files_dir(self, chat_id: str) -> Path:
        return self.root / "files" / chat_id

    def save_file(self, chat_id: str, name: str, data: bytes) -> Path:
        safe = re.sub(r"[^\w.\-一-鿿]+", "_", Path(name).name)[-80:] or "file"
        folder = self.files_dir(chat_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{uuid.uuid4().hex[:6]}-{safe}"
        path.write_bytes(data)
        return path


class Turn:
    """One running agent process: the reply in progress plus anything queued behind it."""

    def __init__(self, chat_id: str, on_done: Any = None):
        self.chat_id = chat_id
        self.started_at = _now()
        self.on_done = on_done         # callable(ok: bool), run after the turn is saved
        self.driver: Any = None        # core.drivers.Driver: the agent's protocol
        self.state: dict = {}          # the driver's own (thread / turn / session ids, RPC numbering)
        self.proc: subprocess.Popen | None = None
        self.cancelled = False
        self.closed = False            # stdin closed: no more messages can go in
        self.wlock = threading.Lock()
        self.blocks: list[dict] = []   # the assistant message being built
        self.tools: dict[str, dict] = {}
        self.asks: dict[str, dict] = {}   # request_id -> pending card block
        self.queue: list[dict] = []    # user messages waiting for the current reply to finish
        self.taken: dict | None = None    # the queued message this reply answers, until it shows anything
        self.last_uuid: str | None = None
        self.usage: dict | None = None
        self.error: str | None = None
        self.flushed_any = False
        # what the window shows under "Working…" while nothing else does: the agent retrying, or its service
        # unreachable. Cleared by the next thing the reply shows. `status_kind`: "retry" | "network".
        self.status: str | None = None
        self.status_kind: str | None = None
        self.status_data: dict = {}
        self.active_at = self.started_at   # the last time the reply showed anything

    def write(self, obj: dict) -> bool:
        with self.wlock:
            if self.closed or not self.proc or not self.proc.stdin:
                return False
            try:
                self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
                self.proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def close(self) -> None:
        with self.wlock:
            self.closed = True
        self.end_input()

    def end_input(self) -> None:
        """Close stdin, which ends the process. `closed` alone (ClaudeDriver.close) only refuses new messages."""
        with self.wlock:
            try:
                if self.proc and self.proc.stdin:
                    self.proc.stdin.close()
            except (OSError, ValueError):
                pass


def user_content(text: str, images: list[dict]) -> Any:
    """The Messages API content for one user message: plain text, or text plus image blocks."""
    if not images:
        return text
    blocks: list[dict] = [{"type": "text", "text": text or t("(see image)")}]
    for im in images:
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": im["media_type"],
                                                   "data": base64.b64encode(Path(im["path"]).read_bytes()).decode()}})
    return blocks


class Workspace:
    """Another folder a chat can run in (e.g. a connected tool's checkout), with what it needs there.

    A chat created with `workspace=<name>` runs its agent in `cwd` instead of the data folder, so
    that folder's CLAUDE.md and skills load. `context()` replaces the window's note for those
    chats, `prepare()` runs before every message (e.g. to sync files the tool reads), and `env`
    is added to the process environment."""

    def __init__(self, name: str, cwd: Path, *, label: str = "", tools: list[str] | None = None,
                 env: dict[str, str] | None = None, add_dirs: list[str] | None = None,
                 context: Any = None, prepare: Any = None):
        self.name, self.cwd, self.label = name, Path(cwd), label or name
        self.tools = tools or []
        self.env = env or {}
        self.add_dirs = add_dirs or []
        self.context = context      # callable() -> str
        self.prepare = prepare      # callable() -> None


class ChatRunner:
    def __init__(self, bus: EventBus, store: ChatStore, cwd: Path, tools: list[str] | None = None,
                 hub: "agents.AgentHub | None" = None):
        self.bus = bus
        self.store = store
        self.cwd = cwd
        self.tools = tools or DEFAULT_TOOLS      # Claude Code's pre-approved tools
        self.hub = hub                           # each agent's info (models, modes…), when the app has one
        self.naming_dir: Path | None = None      # an empty folder the agent names chats in (core/naming.py)
        self.workspaces: dict[str, Workspace] = {}
        # what every chat in the data folder is told besides the window's own context (the tracker's and
        # the browser's commands), so a chat can do anything from any workspace
        self.notes: list[Any] = []    # callable() -> str
        self.turns: dict[str, Turn] = {}
        # callable(chat_id, running: bool): every reply that starts and every one that ends, however it was sent.
        # A workspace whose page shows a chat's state follows it here, not only the reply it started itself (国聘's
        # page said "the AI is reading" after a second message in the read chat ended, 2026-11-15).
        self.on_turn: list[Any] = []
        # callable(chat_id, ok: bool, cancelled: bool): every reply that ends, before on_turn hears it, so a follow-up
        # (resume/app.py's check of the data file) can tell a reply the user stopped from one that finished
        self.on_end: list[Any] = []
        self.limits: dict[str, dict] = {}   # agent id -> its plan's usage windows
        self.default_agent: Any = lambda: agents.DEFAULT   # callable() -> the agent a new chat runs on
        # the app's own code is read-only to every chat (core/codeguard.py); None in tests that don't need it
        self.guard: Any = None
        # a reply quiet this long gets its agent's service probed (core/netcheck.py), then again as often
        self.quiet_after = 30.0
        self.probe: Any = netcheck.unreachable   # callable(hosts) -> the hosts that don't answer

    def workspace(self, chat: dict | None) -> Workspace | None:
        return self.workspaces.get(str((chat or {}).get("workspace") or ""))

    def agent_info(self, agent_id: str):
        return self.hub.info(agent_id) if self.hub else None

    def set_limits(self, agent_id: str, limits: dict) -> None:
        # an update that names no window keeps the windows already known: Codex, on reaching its limit, sends one
        # with none in it after the full one (2026-11-17: the card lost "5 hours 100% / this week 81%" exactly then)
        old = self.limits.get(agent_id) or {}
        if not limits.get("windows") and old.get("windows"):
            limits = {**limits, "windows": old["windows"]}
        self.limits[agent_id] = limits
        self.bus.publish("claude.limits", {**limits, "agent": agent_id})

    def available(self, agent_id: str | None = None) -> bool:
        return agents.get(agent_id).installed()

    def busy(self, chat_id: str) -> bool:
        return chat_id in self.turns

    def running(self) -> list[str]:
        return list(self.turns)

    def waiting(self) -> list[str]:
        """Chats where the agent is waiting for the user (a permission, a question, a plan)."""
        return [cid for cid, t in self.turns.items() if any(a["status"] == "pending" for a in t.asks.values())]

    def live(self, chat_id: str) -> dict | None:
        turn = self.turns.get(chat_id)
        if not turn:
            return None
        return {"blocks": turn.blocks, "queue": turn.queue, "started_at": turn.started_at, "status": turn.status,
                "status_kind": turn.status_kind, "status_data": turn.status_data}

    # ---- public --------------------------------------------------------
    def send(self, chat_id: str, text: str, context: str = "", add_dirs: list[str] | None = None,
             meta: dict | None = None, on_done: Any = None, images: list[dict] | None = None,
             files: list[dict] | None = None, shown: str | None = None, title: str | None = None) -> dict:
        """Start a reply, or queue the message behind the running one. Returns {"queued": bool}.

        `text` goes to the agent; `shown` (default: the same) is what the transcript displays. `title`: the chat's
        name when this message is its first, set by the button that sent it ("星河科技 添加"); a typed first
        message names the chat by its own start."""
        from .drivers import driver_for   # drivers builds on this module
        chat = self.store.meta(chat_id)
        if chat is None:
            raise KeyError(chat_id)
        if chat.get("archived"):
            raise RuntimeError(t("Restore this chat before sending a message."))
        msg = {"role": "user", "text": text if shown is None else shown, "at": _now(), "meta": meta or {},
               "files": [{"name": f["name"], "path": f["path"], "image": f.get("image", False)} for f in files or []]}
        images = images or []
        turn = self.turns.get(chat_id)
        if turn and (turn.closed or turn.cancelled):
            # the reply is over and its process is exiting (or being stopped): wait for it, then start fresh
            end = time.time() + 6
            while chat_id in self.turns and time.time() < end:
                time.sleep(0.05)
            turn = self.turns.get(chat_id)
        if turn:
            if on_done or (meta or {}).get("action") or turn.cancelled or turn.closed:
                raise RuntimeError(t("This chat is still replying; wait or stop it first."))
            item = {"id": uuid.uuid4().hex[:8], "msg": msg, "prompt": text, "images": images}
            turn.queue.append(item)
            self._emit("chat.queue", chat_id, queue=turn.queue)
            return {"queued": True, "id": item["id"]}

        if not chat.get("agent"):   # a chat keeps the agent it first ran on: its session lives there
            # (chats from before agents could be picked were all Claude Code's)
            started = chat.get("session_id") or chat.get("fork") or self.store.messages(chat_id)
            chat = self.store.update_meta(chat_id, touch=False, agent="claude" if started else agents.get(self.default_agent()).id) or chat
        agent = agents.get(chat.get("agent"))
        prefix = agent.command()
        if not prefix:
            if agent.id == "claude":
                raise RuntimeError(t("The claude command was not found. Install Claude Code and sign in first."))
            raise RuntimeError(t("The {cmd} command was not found. Install {name} and sign in first.", cmd=agent.exe, name=agent.name))
        ws = self.workspace(chat)
        if chat.get("workspace") and ws is None:
            raise RuntimeError(t("This chat runs in {name}, which isn't connected right now.", name=chat["workspace"]))
        if ws is not None:
            if ws.prepare:
                try:
                    ws.prepare()
                except Exception:  # noqa: BLE001 - a failed sync shows in the UI; the chat still runs
                    pass
            if ws.context:
                context = ws.context()
        if ws is None or ws.context is None:
            context = "\n".join([context.rstrip(), *(n() for n in self.notes)]).strip() + "\n"
            if os.name == "nt":
                context += "\n" + WINDOWS_TEXT_NOTE
        if self.guard is not None:
            context = context.rstrip() + "\n\n" + GUARD_NOTE.format(root=self.guard.root) + "\n"
        self.store.append(chat_id, msg)
        if chat.get("title") in (None, "", *UNTITLED, t("New chat")):
            if title and str(title).strip():
                self.store.update_meta(chat_id, title=" ".join(str(title).split())[:60])
            else:   # typed: its start for now, the agent's own name for it once it has one
                first = _title_from(text if shown is None else shown)
                self.store.update_meta(chat_id, title=first)
                threading.Thread(target=self._name, args=(chat_id, agent.id, text if shown is None else shown, first),
                                 name="chat-title", daemon=True).start()
        else:
            self.store.update_meta(chat_id)

        dirs = list(add_dirs or []) + (ws.add_dirs if ws else [])
        for f in files or []:
            dirs.append(str(Path(f["path"]).parent))
        spec = {"chat": chat, "prefix": prefix, "prompt": text, "images": images, "context": context,
                "add_dirs": [str(Path(d)) for d in dict.fromkeys(dirs) if d and Path(d).exists()],
                "cwd": ws.cwd if ws else self.cwd,
                # scripts/browser.py sends the chat's id, so the chat drives a browser tab of its own; Python the
                # agent runs speaks UTF-8, not the console's code page (GBK), which the agent read back as "��"
                "env": {"PYTHONUTF8": "1", **os.environ, **(ws.env if ws else {}), "RESUME_STUDIO_CHAT": chat_id,
                        **(self.guard.env() if self.guard else {})},
                "workspace": ws}
        turn = Turn(chat_id, on_done)
        turn.driver = driver_for(agent)
        self.turns[chat_id] = turn
        self._emit("chat.start", chat_id, meta=meta or {}, started_at=turn.started_at)
        self._turned(chat_id, True)
        threading.Thread(target=turn.driver.run, args=(self, turn, spec), daemon=True).start()
        return {"queued": False}

    def unqueue(self, chat_id: str, item_id: str) -> bool:
        turn = self.turns.get(chat_id)
        if not turn:
            return False
        before = len(turn.queue)
        turn.queue[:] = [q for q in turn.queue if q["id"] != item_id]
        self._emit("chat.queue", chat_id, queue=turn.queue)
        return len(turn.queue) != before

    def answer(self, chat_id: str, request_id: str, decision: dict) -> dict:
        """The user's answer to a card: a permission, the agent's question, or its plan."""
        turn = self.turns.get(chat_id)
        ask = turn.asks.get(request_id) if turn else None
        if not ask or ask["status"] != "pending":
            raise KeyError(request_id)
        new_mode = turn.driver.answer(self, turn, ask, decision)
        if new_mode and new_mode in MODES:   # the next reply keeps the mode the user just chose
            self.store.update_meta(chat_id, touch=False, mode=new_mode)
            self._emit("chat.meta", chat_id, meta=self.store.meta(chat_id))
        self._emit("chat.ask", chat_id, ask=ask)
        return ask

    def context_known(self, chat_id: str, detail: dict | None) -> dict | None:
        """What fills the chat's context, as its agent counted it: kept with the chat and shown at once."""
        chat = self.store.meta(chat_id)
        if not detail or not chat:
            return None
        old = {k: v for k, v in (chat.get("context") or {}).items() if k == "model"}
        context = {**old, **detail, "for": chat.get("model_choice")}
        self.store.update_meta(chat_id, touch=False, context=context)
        self._emit("chat.context", chat_id, context=context)
        return context

    def context_usage(self, chat_id: str) -> dict | None:
        """The chat's context counted now, without a message: the conversation is neither read by the model nor
        changed. None when its agent can't say."""
        from .drivers import driver_for
        chat = self.store.meta(chat_id)
        if chat is None:
            raise KeyError(chat_id)
        agent = agents.get(chat.get("agent") or self.default_agent())
        turn = self.turns.get(chat_id)
        return driver_for(agent).context_usage(self, chat, turn)

    def set_live(self, chat_id: str, model: str | None = None, mode: str | None = None) -> None:
        """Apply a picker change to the reply in progress too, where the agent can take it mid-reply."""
        turn = self.turns.get(chat_id)
        if turn and turn.driver:
            turn.driver.set_live(turn, model, mode)

    def cancel(self, chat_id: str) -> None:
        turn = self.turns.get(chat_id)
        if not turn:
            return
        turn.cancelled = True   # before looking for the process: one still starting looks at this (Driver.run)
        self._give_back(turn)
        if not turn.proc:
            return
        # a real interrupt first (the session stays consistent); kill if it does not stop
        sent = turn.driver.interrupt(turn)
        for ask in turn.asks.values():
            if ask["status"] == "pending":
                ask["status"] = "cancelled"
        turn.close()
        threading.Timer(4.0 if sent else 0.0, self._kill, args=(turn,)).start()

    def _give_back(self, turn: Turn) -> None:
        """The messages still queued behind a reply that is over go back to the window, into the box they were typed in."""
        items, turn.queue[:] = list(turn.queue), []
        if items:
            self._emit("chat.queue", turn.chat_id, queue=[])
            self._emit("chat.unsent", turn.chat_id, messages=[{"text": x["msg"]["text"], "files": x["msg"]["files"]} for x in items])

    def _kill(self, turn: Turn) -> None:
        from .drivers import runner_kill
        runner_kill(turn)

    def cancel_all(self) -> None:
        for chat_id in list(self.turns):
            turn = self.turns.get(chat_id)
            if turn:
                turn.cancelled = True
                turn.close()
                self._kill(turn)

    # ---- what the drivers call -------------------------------------------
    def _name(self, chat_id: str, agent_id: str, text: str, first: str) -> None:
        """The agent names the chat (core/naming.py); a name the user gave it meanwhile stays."""
        name = naming.ask(agent_id, text, self.naming_dir or self.store.root.parent / "naming")
        if not name:
            return
        meta = self.store.meta(chat_id)
        if not meta or meta.get("title") != first:
            return
        self.store.update_meta(chat_id, touch=False, title=name)
        self._emit("chat.title", chat_id, title=name)

    def _emit(self, event: str, chat_id: str, **data: Any) -> None:
        if event in _SHOWS_PROGRESS:
            turn = self.turns.get(chat_id)
            if turn is not None:
                turn.active_at = _now()
                if turn.status:
                    self._status(turn, None)
        self.bus.publish(event, {"chat": chat_id, **data})

    def _status(self, turn: Turn, text: str | None, kind: str | None = None, data: dict | None = None) -> None:
        """The line under "Working…": the agent retrying, its service unreachable, or the reply waiting for the
        user to sign in to a site (kind "signin", data {url}). None clears it."""
        if text == turn.status and kind == turn.status_kind:
            return
        turn.status, turn.status_kind = text, (kind if text else None)
        turn.status_data = dict(data or {}) if text else {}
        self.bus.publish("chat.status", {"chat": turn.chat_id, "text": text, "kind": turn.status_kind, "data": turn.status_data})

    def wait_status(self, chat_id: str, text: str | None, kind: str = "signin", data: dict | None = None) -> None:
        """A tool of the reply waits for the user (a sign-in in the browser): say so under "Working…" until it
        returns, the way Claude Code shows a reply that waits on a prompt, instead of a reply that looks stuck."""
        turn = self.turns.get(chat_id)
        if turn is not None:
            self._status(turn, text, kind, data)

    def watch_quiet(self, turn: Turn, agent: Any, poll: float = 1.0) -> None:
        """While the reply runs: once it has shown nothing for `quiet_after` seconds, check that the agent's
        service can be reached at all, and say so under "Working…" when it can't. Never stops the reply."""
        hosts = netcheck.SERVICE_HOSTS.get(agent.id)
        if not hosts:
            return
        probed_at = 0.0
        while self.turns.get(turn.chat_id) is turn and not turn.cancelled and not turn.closed:
            time.sleep(poll)
            now = _now()
            if any(a["status"] == "pending" for a in turn.asks.values()) or turn.status_kind == "signin":
                continue   # waiting for the user, not for the service
            if now - turn.active_at < self.quiet_after or now - probed_at < self.quiet_after:
                continue
            probed_at = now
            try:
                bad = list(self.probe(hosts))
            except Exception:  # noqa: BLE001 - a failed check must never break the reply
                continue
            if self.turns.get(turn.chat_id) is not turn or now < turn.active_at:
                continue   # the reply moved on while the check ran
            if len(bad) == len(hosts):
                self._status(turn, t("Can't reach {host}. {agent} is still waiting for it: check the network, "
                                     "proxy or VPN.", host=" / ".join(bad), agent=agent.name), "network")
            elif turn.status_kind == "network":
                self._status(turn, None)

    def _next(self, turn: Turn) -> bool:
        """After a reply: send the next queued message into the same process."""
        if turn.cancelled or not turn.queue:
            return False
        item = turn.queue.pop(0)
        turn.started_at = turn.active_at = _now()
        turn.taken = item
        self.store.append(turn.chat_id, item["msg"])
        self.store.update_meta(turn.chat_id)
        self._emit("chat.next", turn.chat_id, message=item["msg"], queue=turn.queue, started_at=turn.started_at)
        return turn.driver.send(self, turn, item["prompt"], item["images"])

    def _flush(self, turn: Turn, error: str | None, cost: Any) -> None:
        """One reply is complete: save it and start a fresh assistant message."""
        for x in turn.tools.values():
            if x["status"] == "running":
                x["status"] = "cancelled" if turn.cancelled else "unknown"
        for a in turn.asks.values():
            if a["status"] == "pending":
                a["status"] = "cancelled"
        self.store.append(turn.chat_id, {"role": "assistant", "blocks": turn.blocks, "at": _now(),
                                         "error": None if turn.cancelled else error, "cancelled": turn.cancelled,
                                         "uuid": turn.last_uuid, "cost": cost,
                                         "took": round(_now() - turn.started_at, 1) if turn.started_at else None})
        turn.error = turn.error or error
        turn.flushed_any = True
        turn.taken = None
        turn.blocks, turn.tools, turn.asks = [], {}, {}
        if turn.usage and "used" in turn.usage:   # a window alone would wipe the last known use
            self.store.update_meta(turn.chat_id, touch=False, context=turn.usage)
        self._emit("chat.reply", turn.chat_id, error=None if turn.cancelled else error,
                   context=turn.usage, queue=turn.queue)

    def _finish(self, turn: Turn, cost: Any) -> None:
        if turn.blocks or not turn.flushed_any:   # crashed, cancelled or never answered
            self._flush(turn, None if turn.cancelled else turn.error, cost)
        elif turn.taken and not turn.cancelled:   # taken from the queue as the process was ending: nothing answered it
            msgs = self.store.messages(turn.chat_id)
            if msgs and msgs[-1].get("role") == "user":
                self.store.save_messages(turn.chat_id, msgs[:-1])
                turn.queue.insert(0, turn.taken)
        self._give_back(turn)
        self.store.update_meta(turn.chat_id)
        self.turns.pop(turn.chat_id, None)
        ok = not turn.error and not turn.cancelled
        if turn.on_done:
            try:
                turn.on_done(ok)
            except Exception:  # noqa: BLE001 - a follow-up must never break the chat
                pass
        for fn in list(self.on_end):
            try:
                fn(turn.chat_id, ok, bool(turn.cancelled))
            except Exception:  # noqa: BLE001 - a follow-up must never break the chat
                pass
        self._turned(turn.chat_id, False)
        self._emit("chat.done", turn.chat_id, ok=ok, error=None if turn.cancelled else turn.error,
                   cancelled=turn.cancelled, cost=cost)

    def _turned(self, chat_id: str, running: bool) -> None:
        for fn in list(self.on_turn):
            try:
                fn(chat_id, running)
            except Exception:  # noqa: BLE001 - a page that follows chats must never break one
                pass

    def _text(self, turn: Turn, delta: str, kind: str = "text") -> None:
        if not delta:
            return
        if turn.blocks and turn.blocks[-1]["type"] == kind:
            turn.blocks[-1]["text"] += delta
        else:
            turn.blocks.append({"type": kind, "text": delta})
        self._emit("chat.delta", turn.chat_id, text=delta, kind=kind)

    def _block(self, turn: Turn, block: dict) -> None:
        turn.blocks.append(block)
        self._emit("chat.block", turn.chat_id, block=block)


# events that show the reply moving: each clears the status line and restarts the quiet clock
_SHOWS_PROGRESS = {"chat.delta", "chat.block", "chat.tool", "chat.thinking", "chat.ask"}


def _title_from(text: str) -> str:
    line = " ".join(text.strip().split())
    return (line[:28] + "…") if len(line) > 28 else (line or t("New chat"))


def _tool_hint(name: str | None, inp: dict) -> str:
    for key in ("file_path", "path", "pattern", "command", "skill", "url", "query", "subject", "description"):
        if inp.get(key):
            return str(inp[key])[:160]
    return ""


def _small_input(name: str | None, inp: dict) -> dict:
    """What the UI needs from a tool's input (kept small; the transcript is stored)."""
    keep = {k: inp[k] for k in ("subject", "activeForm", "taskId", "status") if k in inp}
    if name == "TaskCreate" and inp.get("subject"):
        keep["subject"] = str(inp["subject"])[:200]
    if name in ("Bash", "PowerShell") and inp.get("command"):
        step = _browser_step(str(inp["command"]))   # Resume Studio's browser command: shown as a step, not a command line
        if step:
            keep["browser"] = step
        else:   # the whole command, shown above its output when the row is opened (the hint is cut at 160)
            keep["command"] = str(inp["command"])[:CAP]
            if inp.get("description"):
                keep["description"] = str(inp["description"])[:300]
    # what a file edit changed, drawn as a diff when the row is opened (Claude Code's Edit / MultiEdit / Write)
    if name in ("Edit", "MultiEdit"):
        edits = inp.get("edits") if name == "MultiEdit" else [inp]
        keep["edits"] = [{"old": str(e.get("old_string") or "")[:CAP], "new": str(e.get("new_string") or "")[:CAP]}
                         for e in (edits or [])[:8] if isinstance(e, dict)]
    if name == "Write" and isinstance(inp.get("content"), str):
        keep["content"] = inp["content"][:CAP]
        keep["lines"] = inp["content"].count("\n") + 1
    if isinstance(inp.get("diff"), str):   # Codex: a unified diff
        keep["diff"] = inp["diff"][:CAP * 2]
    return keep


CAP = 3000   # characters of a tool's input or output kept for the transcript


def _browser_step(command: str) -> list[dict] | None:
    from .browser import steps_of
    return steps_of(command) or None


def _result_preview(content: Any) -> str:
    if isinstance(content, list):
        content = "\n".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
    # blank lines around it go; the first line's own indent stays (a read file's line numbers are right-aligned)
    text = re.sub(r"\A(?:[ \t]*\r?\n)+", "", str(content or "").rstrip())
    if len(text) <= CAP:
        return text
    # the start and the end: a command's last lines (its summary, its error) matter most
    return text[:CAP // 3].rstrip() + "\n…\n" + text[-(CAP - CAP // 3):].lstrip()
