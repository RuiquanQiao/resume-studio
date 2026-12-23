"""The tables' views (docs/JOB_HUNT.md, 2026-10-19): like a Notion database, each table has several views,
each with its own layout (table, board, calendar or Gantt), columns (order, width, hidden, wrapped), filters, sorts and group.
They belong to the data, so they live in the data folder:

    resume-studio-data/hunt/views.json   {"apps": {"active": "v1", "views": [{id, name, layout, columns, filters, sorts, group}]},
                               "companies": {...}, "platforms": {...}}

The window owns the defaults (it knows each table's properties); this keeps what it saves, cleaned."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from core.i18n import UI_LANGS, t
from core.atomic import replace as atomic_replace

TABLES = ("apps", "companies", "platforms")
# a plugin's collection: p.<plugin>.<collection> (docs/PLUGINS.md)
PLUGIN_TABLE = re.compile(r"^p\.[a-z0-9-]{1,40}\.[a-z][a-z0-9_]{0,31}$")
LAYOUTS = ("table", "board", "calendar", "gantt", "map")
OPS = ("is", "is_not", "contains", "not_contains", "before", "after", "empty", "not_empty")
# as many as anyone makes and as long as fits its tab; the window holds to the same two (web/dbview.js VIEWS_MOST, VIEW_NAME_MOST)
VIEWS_MOST, NAME_MOST = 100, 80
# the window's default views by their English names (web/hunt.js APP_VIEWS, companiesTable, platformsTable)
DEFAULT_NAMES = ("Active", "All", "Board", "Calendar", "Gantt", "Map", "All companies", "All sites")
KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def _s(v: Any, limit: int) -> str:
    return " ".join(str(v or "").split())[:limit]


def _key(v: Any) -> str:
    k = _s(v, 40)
    return k if KEY.match(k) else ""


def _src(v: dict) -> str:
    """The default name a view still carries, in English, so the window says it in today's language. Views saved before
    this was kept have only the name, in the language of that day."""
    if "src" in v:
        return _s(v["src"], 40)
    name = _s(v.get("name"), NAME_MOST)
    return next((d for d in DEFAULT_NAMES if any(name == t(d, ui=lang) for lang in UI_LANGS)), "") if name else ""


def clean_view(v: Any, n: int) -> dict:
    v = v if isinstance(v, dict) else {}
    columns = [c for c in v.get("columns") or [] if isinstance(c, dict)]
    if any(c.get("key") == "deadline" for c in columns):
        # a role's deadline column (until 2026-10-21) became its next step: that column takes its place
        ev = next((c for c in columns if c.get("key") == "events"), {})
        columns = [{**ev, "key": "events"} if c.get("key") == "deadline" else c for c in columns if c.get("key") != "events"]
        v = {**v, "filters": [f for f in v.get("filters") or [] if not (isinstance(f, dict) and f.get("key") == "deadline")],
             "sorts": [{**s, "key": "events"} if isinstance(s, dict) and s.get("key") == "deadline" else s for s in v.get("sorts") or []]}
    cols, seen = [], set()
    for c in columns:
        if not isinstance(c, dict) or not _key(c.get("key")) or c["key"] in seen:
            continue
        seen.add(c["key"])
        w = c.get("width")
        cols.append({"key": c["key"], "width": max(60, min(900, int(w))) if isinstance(w, (int, float)) else None,
                     "hidden": bool(c.get("hidden")), "wrap": bool(c.get("wrap"))})
    filters = []
    for f in v.get("filters") or []:
        if not isinstance(f, dict) or not _key(f.get("key")) or f.get("op") not in OPS:
            continue
        val = f.get("value")
        val = [_s(x, 80) for x in val][:500] if isinstance(val, list) else _s(val, 500)
        filters.append({"key": f["key"], "op": f["op"], "value": val})
    sorts = [{"key": s["key"], "dir": "desc" if s.get("dir") == "desc" else "asc"}
             for s in (v.get("sorts") or []) if isinstance(s, dict) and _key(s.get("key"))][:40]
    src = _src(v)
    return {"id": _s(v.get("id"), 20) or f"v{n}", "name": _s(v.get("name"), NAME_MOST) or t("Table"),
            "layout": v.get("layout") if v.get("layout") in LAYOUTS else "table",
            "columns": cols[:200], "filters": filters[:100], "sorts": sorts,
            "group": _key(v.get("group")), "folded": [_s(x, 80) for x in (v.get("folded") or [])][:1000],
            **({"src": src} if src else {}),
            **({"by_type": True} if v.get("by_type") is True else {}),       # grouped by Type once already (Job sites)
            **({"empties": v["empties"]} if isinstance(v.get("empties"), bool) else {}),   # a board's empty columns, as the user set them
            # columns kept on screen from the left while the table scrolls sideways (the title alone by default)
            "freeze": v["freeze"] if isinstance(v.get("freeze"), int) and not isinstance(v.get("freeze"), bool) and 0 <= v["freeze"] <= 40 else 1}


def clean_table(v: Any) -> dict:
    v = v if isinstance(v, dict) else {}
    views, ids = [], set()
    for i, x in enumerate((v.get("views") or [])[:VIEWS_MOST]):
        cv = clean_view(x, i + 1)
        while cv["id"] in ids:
            cv["id"] += "x"
        ids.add(cv["id"])
        views.append(cv)
    if not views:
        raise ValueError(t("A table keeps at least one view"))
    active = _s(v.get("active"), 20)
    return {"active": active if active in ids else views[0]["id"], "views": views}


class Views:
    def __init__(self, hunt_dir: Path) -> None:
        self.path = Path(hunt_dir) / "views.json"
        self.lock = threading.Lock()

    def all(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        out = {}
        for k in [*TABLES, *(x for x in data if isinstance(x, str) and PLUGIN_TABLE.match(x))]:
            try:
                if k in data:
                    out[k] = clean_table(data[k])
            except ValueError:
                pass
        return out

    def save(self, table: str, value: Any) -> dict:
        if table not in TABLES and not PLUGIN_TABLE.match(table):
            raise KeyError(t("No table “{name}”", name=table))
        tb = clean_table(value)
        with self.lock:
            data = self.all()
            data[table] = tb
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            atomic_replace(tmp, self.path)
        return tb
