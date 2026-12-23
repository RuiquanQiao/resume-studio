"""LaTeX renderer: Jinja2 templates -> .tex -> xelatex -> PDF."""
from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time
import unicodedata
from pathlib import Path

import jinja2

from core.i18n import t

from .. import langs
from . import fonts, tounicode
from .base import Renderer, RenderResult

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates" / "latex"

_TEX_ESCAPES = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
    "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
}
_ESC_RE = re.compile(r"[\\&%$#_{}~^]")
# **bold**, *italic*, [text](url)
_MARK_RE = re.compile(r"\*\*(.+?)\*\*|\*(.+?)\*|\[([^\]]+)\]\(([^)\s]+)\)")
_CJK_RE = re.compile(r"[　-〿぀-ヿ㐀-䶿一-鿿가-힯＀-￯]")


def escape(text: str) -> str:
    return _ESC_RE.sub(lambda m: _TEX_ESCAPES[m.group(0)], str(text))


def escape_url(url: str) -> str:
    return re.sub(r"([%#\\{}])", r"\\\1", str(url))


def markup(text: str) -> str:
    """Escape text for LaTeX while honouring the tiny inline markup."""
    text = str(text or "")
    out, pos = [], 0
    for m in _MARK_RE.finditer(text):
        out.append(escape(text[pos:m.start()]))
        if m.group(1) is not None:
            out.append(r"\textbf{" + markup(m.group(1)) + "}")
        elif m.group(2) is not None:
            out.append(r"\textit{" + markup(m.group(2)) + "}")
        else:
            out.append(r"\href{" + escape_url(m.group(4)) + "}{" + markup(m.group(3)) + "}")
        pos = m.end()
    out.append(escape(text[pos:]))
    return "".join(out)


def _has_cjk(obj) -> bool:
    if isinstance(obj, str):
        return bool(_CJK_RE.search(obj))
    if isinstance(obj, dict):
        return any(_has_cjk(v) for k, v in obj.items() if k != "layout")
    if isinstance(obj, list):
        return any(_has_cjk(v) for v in obj)
    return False


def _read_meta(path: Path) -> dict:
    """First lines of a template: `%% name: ...` / `%% description: ...`."""
    meta = {"id": path.name.removesuffix(".tex.j2"), "name": "", "description": ""}
    for line in path.read_text(encoding="utf-8").splitlines()[:5]:
        m = re.match(r"%%\s*(name|description):\s*(.+)", line)
        if m:
            meta[m.group(1)] = m.group(2).strip()
    meta["name"] = meta["name"] or meta["id"]
    return meta


class LatexRenderer(Renderer):
    source_suffix = ".tex"

    def __init__(self) -> None:
        self.env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)),
            block_start_string="((*", block_end_string="*))",
            variable_start_string="(((", variable_end_string=")))",
            comment_start_string="((=", comment_end_string="=))",
            trim_blocks=True, lstrip_blocks=True, autoescape=False,
            undefined=jinja2.StrictUndefined,
        )
        self.env.filters["tex"] = markup
        self.env.filters["url"] = escape_url
        self.env.filters["num"] = lambda x: f"{float(x):.2f}"
        self.env.filters["bare"] = lambda u: re.sub(r"^(https?://|mailto:)", "", str(u)).rstrip("/")
        self._locks: dict[str, threading.Lock] = {}
        # last good build per folder: (tex, log, result). The .tex is made from the view alone,
        # so the same .tex means the same PDF (edits outside the view, like the fact layer, change nothing)
        self._last: dict[str, tuple[str, str, RenderResult]] = {}

    def templates(self) -> list[dict]:
        # files starting with "_" are shared partials, not selectable templates
        return [_read_meta(p) for p in sorted(TEMPLATE_DIR.glob("*.tex.j2")) if not p.name.startswith("_")]

    def compiler(self) -> str | None:
        return shutil.which("xelatex")

    def render(self, view: dict, build_dir: Path, pdf: bool = True) -> RenderResult:
        t0 = time.time()
        want_pdf = pdf
        build_dir.mkdir(parents=True, exist_ok=True)
        lock = self._locks.setdefault(str(build_dir), threading.Lock())
        with lock:
            try:
                tpl = self.env.get_template(f"{view['template']}.tex.j2")
            except jinja2.TemplateNotFound:
                return RenderResult(False, errors=[t("Template not found: {name}", name=view["template"])])
            try:
                cjk = _has_cjk(view)
                tex = tpl.render(**view, has_cjk=cjk, fonts=fonts.resolve(view["layout"], cjk, langs.script(view.get("lang") or "en")))
            except jinja2.TemplateError as e:
                return RenderResult(False, errors=[t("Template error: {error}", error=e)])
            last = self._last.get(str(build_dir))
            if last and last[0] == tex and (not want_pdf or (last[2].pdf and last[2].pdf.exists())):
                prev = last[2]
                return RenderResult(True, pages=prev.pages, pdf=prev.pdf, source=prev.source,
                                    seconds=prev.seconds, lines=_bullet_lines(last[1], view),
                                    meta=_meta_lines(last[1], view), wide=_wide_lines(last[1], view),
                                    lacking=_lacking(last[1]), cached=True)
            self._last.pop(str(build_dir), None)
            src = build_dir / "main.tex"
            src.write_text(tex, encoding="utf-8")
            exe = self.compiler()
            if not exe:
                return RenderResult(False, source=src, errors=[t("xelatex not found. Install TeX Live or MiKTeX.")])
            # -no-pdf stops at the .xdv: the layout (and the line counts in the log) without the
            # PDF driver, which takes a good third of the time
            try:
                proc = subprocess.run(
                    [exe, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error",
                     *([] if want_pdf else ["-no-pdf"]), "main.tex"],
                    cwd=str(build_dir), capture_output=True, timeout=120,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired:
                return RenderResult(False, source=src, errors=[t("xelatex timed out (120 s)")])
            log_path = build_dir / "main.log"
            log = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else \
                proc.stdout.decode("utf-8", errors="replace")
            out = build_dir / ("main.pdf" if want_pdf else "main.xdv")
            pages = 0
            m = re.search(r"Output written on .*?\((\d+) pages?", log, re.S)
            if m:
                pages = int(m.group(1))
            errors = []
            if proc.returncode != 0 or not out.exists():
                errors = [ln for ln in log.splitlines()
                          if ln.startswith("!") or re.match(r".*main\.tex:\d+:", ln)][:8] \
                    or [t("xelatex failed, see main.log")]
                font = _NO_FONT_RE.search(re.sub(r"\n\(fontspec\)\s+", " ", log))   # the message wraps in the log
                if font:   # the one failure the user causes from the window: a font name typed under Layout
                    errors = [t("The font “{name}” is not installed on this computer. Please choose another one under Layout", name=font.group(1))]
            elif want_pdf:
                # a recruiting system reads the text layer: give every font one a parser can read
                try:
                    tounicode.repair(out)
                except Exception:  # noqa: BLE001 - a PDF that can't be repaired is still the PDF TeX made
                    pass
            result = RenderResult(ok=not errors, pages=pages, pdf=out if want_pdf and out.exists() else None,
                                  source=src, seconds=time.time() - t0, errors=errors,
                                  lines=_bullet_lines(log, view), meta=_meta_lines(log, view),
                                  wide=_wide_lines(log, view), lacking=_lacking(log))
            if result.ok:
                self._last[str(build_dir)] = (tex, log, result)
            return result


_NO_FONT_RE = re.compile(r'The font "([^"]+)" cannot be found')
_WIDE_RE = re.compile(r"^RSAT (\S+)|^Overfull \\hbox \(([\d.]+)pt too wide\)", re.M)
WIDE_FROM = 3.0   # pt past the margin: less is a rounding nobody sees


def _wide_lines(log: str, view: dict) -> list[dict]:
    """Lines that run past the right margin (a long address has nowhere to break), by where they are: \\rsat says in
    the log what comes next, and TeX says after it how far a line stuck out."""
    ids = {str(e["ref"]): e["id"] for s in view.get("sections", []) for e in s.get("entries", [])}
    out: dict[str, float] = {}
    at = ""
    for m in _WIDE_RE.finditer(log):
        if m.group(1):
            where = m.group(1)
            at = "s:" + view["sections"][int(where[1:])]["id"] if where.startswith("s") else ids.get(where, "")
        elif float(m.group(2)) >= WIDE_FROM:
            out[at] = max(out.get(at, 0), float(m.group(2)))
    return [{"where": k, "pt": round(v, 1)} for k, v in out.items()]


_LACKING_RE = re.compile(r"Missing character: There is no (\S+)")


def _lacking(log: str) -> list[str]:
    """Characters no font of the page has (an emoji): they print as an empty box."""
    return [c for c in dict.fromkeys(_LACKING_RE.findall(log)) if unicodedata.category(c[0]) not in ("Mn", "Cf", "Cc")][:12]


_RSLINE_RE = re.compile(r"^RSLINE (\d+)\.(\d+) (\d+) ([\d.]+)pt ([\d.]+)pt", re.M)


def _fit_refs(view: dict) -> dict:
    """{ref: entry id} of the entries held to the length range: only those in a section that fits (model.section_fits:
    experience, internships, projects by default). The others are not measured at all, so nothing flags them."""
    return {e["ref"]: e["id"] for s in view.get("sections", []) if s.get("fit", True) for e in s.get("entries", [])}


def _bullet_lines(log: str, view: dict) -> dict:
    """Read what \\rsitem wrote to the log: lines per bullet and how full the text is."""
    ids = _fit_refs(view)
    out: dict = {}
    for m in _RSLINE_RE.finditer(log):
        eid = ids.get(int(m.group(1)))
        if eid is None:
            continue
        width, line = float(m.group(4)), float(m.group(5))
        out.setdefault(eid, {})[m.group(2)] = {"n": int(m.group(3)), "fill": round(width / line, 3) if line else 0}
    return out


_RSMETA_RE = re.compile(r"^RSMETA (\d+) (\w+) (\d+) ([\d.]+)pt ([\d.]+)pt", re.M)


def _meta_lines(log: str, view: dict) -> dict:
    """Read what \\rsmeta wrote: each entry's lines under its title, {entry_id: {kind: {n, fill}}} (kind `tech`: the
    line with the tech keywords, `sub`: a subtitle line without them, `link`: a link line)."""
    ids = _fit_refs(view)
    out: dict = {}
    for m in _RSMETA_RE.finditer(log):
        eid = ids.get(int(m.group(1)))
        if eid is not None:
            width, line = float(m.group(4)), float(m.group(5))
            out.setdefault(eid, {})[m.group(2)] = {"n": int(m.group(3)), "fill": round(width / line, 3) if line else 0}
    return out
