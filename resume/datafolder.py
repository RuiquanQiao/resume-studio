"""Taking the user's data elsewhere: all of it as one zip, or all of it moved to another folder.

The data is the data file, its `resume-studio-data/` folder (without `.cache`, which the app rebuilds)
and the export folder when it sits inside the data file's folder. This computer's part (its settings, the app's
browser profile with the user's sign-ins: core/places.py) is not part of it and never goes along.
"""
from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

from core import relocate
from core.chat import ChatStore
from core.i18n import t
from core.store import CACHE_DIR, DATA_DIR

from .service import Studio
from core.atomic import replace as atomic_replace


def parts(studio: Studio) -> list[tuple[Path, str]]:
    """(path on disk, name inside the data folder) of every piece there is."""
    doc, _ = studio.store.load()
    out = [(studio.store.path, studio.store.path.name)]
    if studio.store.state_dir.is_dir():
        out.append((studio.store.state_dir, DATA_DIR))
    raw = str((doc.get("settings") or {}).get("export_dir") or "exports")
    exports = (studio.data_dir / raw).resolve()
    if exports.is_dir() and exports.is_relative_to(studio.data_dir) and exports != studio.data_dir:
        out.append((exports, exports.relative_to(studio.data_dir).as_posix()))
    return out


def _files(src: Path):
    """Every file under `src` but the cache, with its path relative to `src`."""
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src)
        if p.is_file() and rel.parts[0] != CACHE_DIR:
            yield p, rel


def export_zip(studio: Studio, target: Path) -> int:
    """Write the whole data into `target` (a .zip); returns how many files went in."""
    n = 0
    tmp = target.with_name(target.name + ".part")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for src, name in parts(studio):
                if src.is_file():
                    z.write(src, name)
                    n += 1
                    continue
                for p, rel in _files(src):
                    z.write(p, f"{name}/{rel.as_posix()}")
                    n += 1
        atomic_replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return n


def check_move(studio: Studio, folder: Path) -> None:
    """Raise ValueError (said to the user) when the data can't go into `folder`."""
    if folder == studio.data_dir:
        raise ValueError(t("Your data is already in this folder."))
    if folder.is_relative_to(studio.store.state_dir):
        raise ValueError(t("Pick a folder outside {name}.", name=DATA_DIR))
    taken = [name for _, name in parts(studio) if (folder / name).exists()]
    if taken:
        raise ValueError(t("This folder already has {names}; pick an empty one, or open that data file instead.",
                           names=", ".join(taken)))


def move_to(studio: Studio, folder: Path) -> tuple[Path, list[str]]:
    """Copy every piece into `folder`, each file compared with its original (core/relocate.py), then take the originals
    away (the recycle bin on Windows). Returns the new data file and what could not be removed at the old place (the
    copy is complete either way)."""
    check_move(studio, folder)
    pieces = parts(studio)
    done: list[Path] = []
    pairs: list[tuple[Path, Path]] = []
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for src, name in pieces:
            dst = folder / name
            done.append(dst)
            pairs += [(src, dst)] if src.is_file() else [(src / r, dst / r) for r in relocate.files(src, _not_moved)]
        relocate.copy_checked(pairs)
    except OSError:
        for d in done:   # nothing half-moved: the old place stays the one in use
            shutil.rmtree(d, ignore_errors=True) if d.is_dir() else d.unlink(missing_ok=True)
        raise
    _repoint_chats(folder / DATA_DIR / "chats", studio.store.state_dir, folder / DATA_DIR)
    chats = ChatStore(folder / DATA_DIR / "chats").list()
    relocate.follow_sessions([c["session_id"] for c in chats if c.get("session_id") and (c.get("agent") or "claude") == "claude"],
                             studio.data_dir, folder)
    return folder / studio.store.path.name, relocate.discard([src for src, _ in pieces])


def _not_moved(rel: Path) -> bool:
    """In resume-studio-data: what a window writes for itself while it runs, and what is made again in a moment."""
    return rel.parts[0] == CACHE_DIR and len(rel.parts) == 2 and rel.name in ("server.json", "build", "naming", "browser")


def _repoint_chats(chats: Path, old: Path, new: Path) -> None:
    """Attachments are named by their full path in the chats' records: point them at the new place."""
    pairs = [(json.dumps(str(old), ensure_ascii=False)[1:-1], json.dumps(str(new), ensure_ascii=False)[1:-1]),
             (old.as_posix(), new.as_posix())]
    for f in chats.rglob("*.json") if chats.is_dir() else []:
        text = f.read_text(encoding="utf-8")
        fixed = text
        for a, b in pairs:
            fixed = fixed.replace(a, b)
        if fixed != text:
            f.write_text(fixed, encoding="utf-8")
