from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class RenderResult:
    ok: bool
    pages: int = 0
    pdf: Path | None = None
    source: Path | None = None       # the generated .tex / .typ
    seconds: float = 0.0
    errors: list[str] = field(default_factory=list)
    # per bullet: {entry_id: {bullet_index: {"n": lines, "fill": natural width / line width}}}
    lines: dict = field(default_factory=dict)
    cached: bool = False             # same source as the last build: the compiler did not run
    # each entry's lines under its title: {entry_id: {kind: {"n": lines, "fill": ...}}} (latex.py _meta_lines)
    meta: dict = field(default_factory=dict)

    # what the page can't hold or show: [{"where": entry id | "s:<section id>" | "" (the top), "pt": past the margin}],
    # and the characters the fonts have no shape for
    wide: list = field(default_factory=list)
    lacking: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return {"ok": self.ok, "pages": self.pages, "seconds": round(self.seconds, 2),
                "pdf": str(self.pdf) if self.pdf else None,
                "source": str(self.source) if self.source else None, "errors": self.errors,
                "lines": self.lines, "meta": self.meta, "wide": self.wide, "lacking": self.lacking, "cached": self.cached}


class Renderer(ABC):
    """Turns a view (see model.build_view) into a PDF inside `build_dir`."""

    source_suffix = ".txt"

    @abstractmethod
    def templates(self) -> list[dict]:
        """[{id, name, description}]"""

    @abstractmethod
    def render(self, view: dict, build_dir: Path, pdf: bool = True) -> RenderResult:
        """pdf=False: only lay the text out (page count and line counts), skipping the PDF itself."""
