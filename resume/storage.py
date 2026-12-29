"""What Resume Studio keeps of the user's, where, and how much: the list in Settings → Data."""
from __future__ import annotations

import os
from pathlib import Path

from core import places, relocate
from core.i18n import t
from core.store import CACHE_DIR

from .service import Studio


def _size(paths: list[Path], skip=lambda rel: False) -> tuple[int, int]:
    """(bytes, files) under `paths`."""
    size = n = 0
    for p in paths:
        try:
            if p.is_file():
                size, n = size + p.stat().st_size, n + 1
            elif p.is_dir():
                for rel in relocate.files(p, skip):
                    size, n = size + (p / rel).stat().st_size, n + 1
        except OSError:      # a file that went away meanwhile
            continue
    return size, n


def _row(name: str, paths: list[Path], skip=lambda rel: False) -> dict | None:
    size, n = _size(paths, skip)
    return {"name": name, "size": size, "files": n} if n else None


def data_part(studio: Studio) -> dict:
    s = studio.store.state_dir
    doc = studio.store.peek()
    exports = (studio.data_dir / str((doc.get("settings") or {}).get("export_dir") or "exports")).resolve()
    known = {"hunt": t("Companies, applications and postings"), "autofill": t("Application profiles"),
             "plan": t("Job-search plan"), "interview": t("Interview preparation"), "plugins": t("Plugin records"),
             "chats": t("AI conversations"), "materials": t("Attachments and materials")}
    rows = [_row(t("Experience library and resumes"), [studio.store.path, s / "subsets", s / "evidence.json"])]
    rows += [_row(label, [s / name, *s.glob(name + ".json"), *s.glob(name + "s.json")]) for name, label in known.items()]
    rows.append(_row(t("Earlier versions of the data file"), [s / "history"]))
    rows.append(_row(t("Exported PDFs"), [exports]))
    taken = {*known, "subsets", "evidence.json", "history", CACHE_DIR}
    taken |= {f"{k}.json" for k in known} | {f"{k}s.json" for k in known}
    rows.append(_row(t("Other records"), [p for p in s.iterdir() if p.name not in taken] if s.is_dir() else []))
    rows.append(_row(t("Cache (rebuilt when needed)"), [s / CACHE_DIR]))
    return {"file": str(studio.store.path), "folder": str(studio.data_dir), "rows": [r for r in rows if r],
            "in_app": places.inside_app(studio.data_dir)}


def local_part(home: Path) -> dict:
    cache = lambda rel: rel.name in relocate.REBUILT  # noqa: E731
    rows = [_row(t("App settings"), list(home.glob("*.json"))),
            _row(t("Sign-ins of the app's browser"), [home / "browser"], cache),
            _row(t("Installed plugins"), [home / "plugins"]),
            _row(t("Installed tools"), [home / "providers"]),
            _row(t("Window state"), [home / "webview"], cache),
            _row(t("Logs"), [home / "logs", *home.glob("*.txt")])]
    total = sum(_size([home / d])[0] for d in ("browser", "webview")) - sum(r["size"] for r in rows if r and r["name"] in (
        t("Sign-ins of the app's browser"), t("Window state")))
    if total > 0:
        rows.append({"name": t("Cache (rebuilt when needed)"), "size": total, "files": 1})
    goal = places.pointer().get("next")
    return {"folder": str(home), "rows": [r for r in rows if r], "in_app": places.inside_app(home),
            "next": goal if goal and Path(goal) != home else None, "fixed": bool(os.environ.get("RESUME_STUDIO_PREFS"))}


def agent_part(studio: Studio, chats: list[dict]) -> list[dict]:
    """The agents' own copies of the conversations: theirs to keep, in their own folders."""
    from core import agents
    out = []
    for aid in dict.fromkeys((c.get("agent") or "claude") for c in chats if c.get("session_id")):
        a = agents.get(aid)
        env, sub = {"claude": ("CLAUDE_CONFIG_DIR", ".claude"), "codex": ("CODEX_HOME", ".codex")}.get(aid, ("", ""))
        if not sub:
            continue
        home = Path(os.environ.get(env) or Path.home() / sub)
        folder = home / "projects" / relocate.slug(studio.data_dir) if aid == "claude" else home / "sessions"
        out.append({"id": aid, "name": a.name, "folder": str(folder if folder.is_dir() else home)})
    return out


def local_goal(picked: Path, now: Path) -> Path:
    """Where this computer's part goes when the user picked `picked`: that folder when it is empty, else one of its
    own inside it. Raises ValueError (said to the user) when it can't go there."""
    goal = picked
    if picked != places.default_local() and picked.is_dir() and any(picked.iterdir()):
        goal = picked / "Resume Studio"
    if goal == now or goal.is_relative_to(now) or now.is_relative_to(goal):
        raise ValueError(t("Pick a folder outside {name}.", name=now))
    if goal != places.default_local() and goal.is_dir() and any(goal.iterdir()):
        raise ValueError(t("{path} is not empty; pick another folder.", path=goal))
    return goal


def leftover(studio: Studio) -> str | None:
    """Data of an older version still in the app's folder while another file is in use."""
    for p in (places.OLD_DATA / places.FILE, places.OLDEST_DATA):
        if p.is_file() and p != studio.store.path:
            return str(p)
    return None


def overview(studio: Studio, chats: list[dict], home: Path) -> dict:
    return {"data": data_part(studio), "local": local_part(home), "agents": agent_part(studio, chats),
            "leftover": leftover(studio)}
