"""Round-trip YAML store shared by the UI and Claude Code.

The file on disk is the single source of truth. Every read goes to disk, so edits
made outside the UI (by Claude Code or by hand) are never lost. Writes are atomic
and the previous version is kept under resume-studio-data/history/ as a local safety net
between git commits.

Next to the data file sits one folder, `resume-studio-data/`, with everything else the user made
(companies, applications, the plan, subsets' versions, chats, history). The data file and that
folder are the user's whole data: copy both to take it elsewhere. Inside it, `.cache/` holds what
the app builds again by itself (LaTeX builds, screenshots, agents' info, the running window's
address); it is safe to delete and is left out of an export.
"""
from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import io
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

DATA_DIR = "resume-studio-data"   # next to the data file: the user's own records
CACHE_DIR = ".cache"              # inside DATA_DIR: rebuilt on demand, never exported
OLD_DATA_DIR = ".studio"          # before 2026-10-28: records and caches together, hidden
# what moves from an old .studio into .cache: none of it is the user's work
CACHE_ITEMS = ("build", "browser", "server.json", "claude-info.json", "agent-*.json")


def data_dirs(data_file: str | os.PathLike) -> tuple[Path, Path]:
    """(records folder, cache folder) of a data file. An old `.studio` next to it becomes the
    records folder the first time, its caches moved into `.cache`. While that can't be renamed
    (a window of an older version still has files open in it) it stays in use as it is."""
    folder = Path(data_file).resolve().parent
    new, old = folder / DATA_DIR, folder / OLD_DATA_DIR
    if old.is_dir() and not new.exists():
        for wait in (0.05, 0.1, 0.2, 0.4, 0.8, None):   # a virus scan holds fresh files for a moment
            try:
                old.rename(new)
                break
            except OSError:
                if wait is None:
                    return old, old / CACHE_DIR
                time.sleep(wait)
        cache = new / CACHE_DIR
        for pattern in CACHE_ITEMS:
            for p in list(new.glob(pattern)):
                cache.mkdir(exist_ok=True)
                try:
                    p.rename(cache / p.name)
                except OSError:
                    pass   # it stays where it was; nothing reads it there, nothing breaks
    return new, new / CACHE_DIR


def to_plain(node: Any) -> Any:
    """Convert ruamel nodes to JSON-safe plain Python values."""
    if isinstance(node, dict):
        return {str(k): to_plain(v) for k, v in node.items()}
    if isinstance(node, (list, tuple)):
        return [to_plain(v) for v in node]
    if isinstance(node, (_dt.date, _dt.datetime)):
        return node.isoformat()
    if isinstance(node, bool) or node is None:
        return node
    if isinstance(node, int):
        return int(node)
    if isinstance(node, float):
        return float(node)
    return str(node)


def fingerprint(value: Any) -> str:
    """Stable short hash of a plain value, used for optimistic concurrency."""
    raw = json.dumps(to_plain(value), sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def merge_into(target: Any, new: Any) -> Any:
    """Update a ruamel container in place so untouched keys keep their comments.

    Returns the value that should be stored (the same container when merged).
    """
    if isinstance(target, dict) and isinstance(new, dict):
        for key in [k for k in target.keys() if k not in new]:
            del target[key]
        for key, value in new.items():
            if key in target:
                target[key] = merge_into(target[key], value)
            else:
                target[key] = value
        return target
    if isinstance(target, list) and isinstance(new, list):
        # update in place, position by position: comments attached to items survive
        for i, value in enumerate(new):
            if i >= len(target):
                target.append(value)
            elif isinstance(target[i], dict) and isinstance(value, dict):
                merge_into(target[i], value)
            elif target[i] != value:
                target[i] = value
        while len(target) > len(new):
            del target[-1]
        return target
    return new


class YamlStore:
    def __init__(self, path: str | os.PathLike, history_keep: int = 100, upgrade=None):
        self.path = Path(path).resolve()
        self.upgrade = upgrade  # brings an older document up to date in memory, on every read
        self.state_dir, self.cache_dir = data_dirs(self.path)
        self.history_dir = self.state_dir / "history"
        self.history_keep = history_keep
        self.lock = threading.RLock()
        self._yaml = YAML()
        self._yaml.preserve_quotes = True
        self._yaml.width = 4096
        self._yaml.indent(mapping=2, sequence=4, offset=2)
        self._yaml.allow_unicode = True
        self._parsed: tuple[str, Any] | None = None   # (digest, document) of the text parsed last; never handed out
        self._wrote: set[str] = set()   # digests of the texts this store wrote lately: a change to one is its own

    # ---- reading -------------------------------------------------------
    def exists(self) -> bool:
        return self.path.exists()

    def read_text(self) -> str:
        return self.path.read_text(encoding="utf-8")

    @staticmethod
    def digest_text(text: str) -> str:
        return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]

    def load(self) -> tuple[Any, str]:
        """Return (round-trip document, digest of the file text).

        The text is always read from disk; only parsing it is skipped when it is the text parsed
        last time (most requests read an unchanged file, and a round-trip parse is the slow part).
        Callers get their own copy, free to change and save."""
        with self.lock:
            digest = self._current()
            return copy.deepcopy(self._parsed[1]), digest

    def peek(self) -> Any:
        """The document as the file holds it now, shared, for a caller that only reads a setting or two: load()'s
        copy of the whole document costs more than the rest of a look at the job-hunt table. Never change it."""
        with self.lock:
            self._current()
            return self._parsed[1]

    def _current(self) -> str:
        """Parse the file as it is now (unless it is the text parsed last), and return its digest. Another program
        writing the file in place (Claude Code's Edit tool, an editor) empties it for a moment: a read then found
        no document, and the request failed with a 500 (CI, 2026-12-02). An empty or unreadable text is read again
        for a moment before it counts."""
        for wait in (0.05, 0.1, 0.2, 0.4, 0.8):
            text = self.read_text()
            digest = self.digest_text(text)
            if self._parsed is not None and self._parsed[0] == digest:
                return digest
            if text.strip():
                try:
                    self._parsed = (digest, self.parse(text))
                    return digest
                except Exception:  # noqa: BLE001 - half written: read it again below, or say so after the last try
                    pass
            time.sleep(wait)
        text = self.read_text()
        digest = self.digest_text(text)
        if self._parsed is None or self._parsed[0] != digest:
            self._parsed = (digest, self.parse(text))
        return digest

    def parse(self, text: str) -> Any:
        doc = self._yaml.load(text)
        if self.upgrade:
            self.upgrade(doc)
        return doc

    def dump(self, doc: Any) -> str:
        buf = io.StringIO()
        self._yaml.dump(doc, buf)
        return buf.getvalue()

    # ---- writing -------------------------------------------------------
    def save(self, doc: Any) -> str:
        with self.lock:
            return self.write_text(self.dump(doc))

    def write_text(self, text: str) -> str:
        with self.lock:
            self._snapshot()
            digest = self.digest_text(text)
            self._wrote = (self._wrote | {digest}) if len(self._wrote) < 64 else {digest}
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8", newline="\n")
            self._replace(tmp)
            return digest

    def keep_outside(self, old_text: str, new_digest: str) -> None:
        """The file changed and the window didn't write it (an AI's edit, an editor): keep the text it had until
        then, as a save keeps the one before it. Without this, fifteen days of AI edits left no copy to go back
        to, and one that wrote seven entries twice could not be undone (2026-12-17)."""
        with self.lock:
            if new_digest in self._wrote or not old_text.strip():
                return
            self._snapshot(old_text.encode("utf-8"), "-outside")

    def _replace(self, tmp: Path) -> None:
        """Move the new text into place. On Windows a reader that has the file open for a moment (the
        window's watcher, an editor, a virus scanner) makes the swap fail, so it is retried briefly."""
        for wait in (0.02, 0.05, 0.1, 0.2, 0.4):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                time.sleep(wait)
        os.replace(tmp, self.path)

    def _snapshot(self, data: bytes | None = None, tag: str = "") -> None:
        if data is None:
            if not self.path.exists():
                return
            data = self.path.read_bytes()
        self.history_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        (self.history_dir / f"{stamp}{tag}.yaml").write_bytes(data)
        snaps = sorted(self.history_dir.glob("*.yaml"))
        for old in snaps[: max(0, len(snaps) - self.history_keep)]:
            try:
                old.unlink()
            except OSError:
                pass
