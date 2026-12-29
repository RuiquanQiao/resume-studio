// The layout checker (TESTING.md, "Layout checks"): looks at what is on screen the way a reviewer would
// and lists what is broken. Run in the page by tests/e2e/test_layout.py; returns [{kind, el, detail}].
//
//   squeezed  text pushed into a column a few letters wide (one word per line)
//   broken    a name (one word, a short term with no spaces) split over two or more lines
//   wrapped   a compact button, tab or chip whose label broke over two lines
//   hidden    a heading or note cut to an ellipsis (they wrap; a compact label may be cut, its hover shows the rest)
//   cut       an element cut off by a container that hides its overflow
//   sticks    an element painting outside the box it belongs to, over its neighbours
//   spills    text running past its own box (nothing clips it), over its neighbours, or out of a drawn box's bottom
//   scrolls   a pane or box that scrolls sideways when it should not
//   overlap   two controls on top of each other
//   tiny      an icon under 12px, one of a button that is only an icon under 14px, or such a button under 20px
//   off-scale text in a size outside the type scale (--fs-title / head / body / meta)
//
// Things meant to break these rules (a popover, a sideways-scrolling table) are skipped by `opts.skip`,
// a list of CSS selectors, each with its reason in test_layout.py.
(opts) => {
  const skip = (opts && opts.skip) || [];
  const out = [];
  const seen = new Set();
  const report = (kind, el, detail) => {
    const key = kind + "|" + name(el);
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ kind, el: name(el), detail });
  };
  const name = (el) => {
    const parts = [];
    for (let n = el, i = 0; n && n.nodeType === 1 && i < 3; n = n.parentElement, i++) {
      let s = n.tagName.toLowerCase();
      if (n.id) { parts.unshift(s + "#" + n.id); break; }
      const cls = [...n.classList].slice(0, 3).join(".");
      if (cls) s += "." + cls;
      parts.unshift(s);
    }
    const text = (el.innerText || el.value || "").trim().replace(/\s+/g, " ").slice(0, 40);
    return parts.join(" > ") + (text ? ` "${text}"` : "");
  };
  const skipped = (el) => skip.some((s) => el.closest(s));
  const shown = (el) => el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
  const css = (el) => getComputedStyle(el);
  const px = (v) => parseFloat(v) || 0;

  // the part of the window an element can actually be seen in: the viewport cut by every
  // ancestor that clips (overflow other than visible)
  const clipOf = (el) => {
    let r = { l: 0, t: 0, r: innerWidth, b: innerHeight };
    for (let n = el.parentElement; n && n !== document.documentElement; n = n.parentElement) {
      const s = css(n);
      if (s.position === "fixed") break;
      if (s.overflowX !== "visible" || s.overflowY !== "visible") {
        const b = n.getBoundingClientRect();
        r = { l: Math.max(r.l, b.left), t: Math.max(r.t, b.top), r: Math.min(r.r, b.right), b: Math.min(r.b, b.bottom) };
      }
    }
    return r;
  };
  const inView = (el) => {
    const b = el.getBoundingClientRect(), c = clipOf(el);
    // a box squeezed to 0px wide still shows its text (overflowing it): that is the worst case, not "hidden"
    return (b.width >= 1 || b.height >= 1) && b.right >= c.l && b.left <= c.r && b.bottom > c.t && b.top < c.b;
  };
  // floating layers (menus, tooltips, dialogs, sticky bars) are meant to sit over other things
  const floats = (el, upTo) => {
    for (let n = el; n && n !== upTo; n = n.parentElement) {
      const p = css(n).position;
      if (p === "fixed" || p === "sticky" || p === "absolute") return true;
    }
    return false;
  };

  const all = [...document.body.querySelectorAll("*")].filter((el) =>
    !["SCRIPT", "STYLE", "svg", "path", "IFRAME", "IMG", "CANVAS", "BR", "OPTION"].includes(el.tagName)
    && css(el).clipPath !== "inset(50%)"   // a label kept for screen readers only (style.css, icon-only buttons)
    && !(el instanceof SVGElement) && !skipped(el) && shown(el) && inView(el));

  // lines a text node is laid out on
  const lineCount = (el) => {
    const tops = [];
    for (const node of el.childNodes) {
      if (node.nodeType !== 3 || !node.textContent.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const r of range.getClientRects()) {
        if (r.width < 1) continue;
        if (!tops.some((t) => Math.abs(t - r.top) < r.height / 2)) tops.push(r.top);
      }
    }
    return tops.length;
  };
  const ownText = (el) => [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join("").trim();
  // whether a text, on one line in the element's font, with the element's own padding and border, fits in the
  // width its parent lays out (the parent's content box)
  const pen = document.createElement("canvas").getContext("2d");
  const fitsOneLine = (el, s, text) => {
    const p = el.parentElement;
    if (!p) return true;
    pen.font = s.font || `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
    const own = px(s.paddingLeft) + px(s.paddingRight) + px(s.borderLeftWidth) + px(s.borderRightWidth);
    const ps = css(p);
    const room = p.clientWidth - px(ps.paddingLeft) - px(ps.paddingRight);
    return pen.measureText(text).width + own <= room + 1;
  };

  // the type scale (style.css :root): text on screen comes in these sizes and no other
  // in its own region: the chat pane and what opens from it keep the Latin sizes in every language (2026-11-17)
  const root = getComputedStyle(document.documentElement);
  const scaleOf = (s) => ["--fs-title", "--fs-head", "--fs-body", "--fs-meta"].map((v) => px(s.getPropertyValue(v)));
  const mainScale = scaleOf(root);
  const chatEl = document.querySelector(".pane.left");
  const chatScale = chatEl ? scaleOf(getComputedStyle(chatEl)) : mainScale;
  const letterIcon = px(root.getPropertyValue("--icon-letter"));

  for (const el of all) {
    const s = css(el), b = el.getBoundingClientRect();
    const fs = px(s.fontSize) || 13;
    const text = ownText(el);

    // off-scale: text in a size that is none of the four roles (a number written in the CSS, a browser default
    // such as a button's 13.33px, an em that multiplied). Added 2026-11-15 when sizes had drifted below the scale.
    const typed = ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);
    const scale = el.closest(".pane.left, .from-chat") ? chatScale : mainScale;
    if ((text || typed) && scale.every((v) => Math.abs(v - fs) > 0.05)
        && !(el.matches(".ws-mono") && Math.abs(fs - letterIcon) < 0.05))
      report("off-scale", el, `font-size ${fs}px is none of ${scale.join(" / ")}`);

    // squeezed: three or more lines in a box narrower than six letters
    if (text.length >= 8) {
      const lines = lineCount(el);
      const width = b.width - px(s.paddingLeft) - px(s.paddingRight);
      if (lines >= 3 && width < fs * 6) report("squeezed", el, `${lines} lines in ${Math.round(width)}px`);
    }

    // broken: a name (one word, or a short term with no spaces: 大纲, 教育背景, Gliederung) split over lines.
    // Chinese can break between any two characters, so a flex row squeezing its label (min-width: auto is
    // one character for Chinese) stacks it one character a line; Latin can't break inside a word and spills
    // instead. A label or title is one line: it keeps its width (flex: none) or ends in an ellipsis.
    // Added 2026-12-15 after 大纲 and 教育背景 were each found stacked over two lines.
    // A table cell is a paragraph of its own: only a short term (up to 6) is held to one line there.
    // Only a name that had the room is held to it: one wider on one line than all its parent gives (a title in a
    // column the user narrowed and set to wrap, a status in a column narrower than its pill) wraps by design;
    // squeezed beside its neighbours, or broken at the end of a line of text, it had the room (2026-12-16: CI
    // flagged every role title in a wrapped column).
    if (text && !/\s/.test(text) && [...text].length <= (el.matches("td, th") ? 6 : 12) && lineCount(el) >= 2
        && !el.matches("[data-wrap]") && fitsOneLine(el, s, text))
      report("broken", el, `the name is split over ${lineCount(el)} lines`);

    // wrapped: a button or chip label over two lines
    // compact controls by name, and by look: any inline box with its own fill or outline (a badge, a pill, a
    // tab) whatever its class is called; a card or row may wrap
    const boxed = s.backgroundColor !== "rgba(0, 0, 0, 0)" || px(s.borderTopWidth) > 0 || s.boxShadow !== "none";
    // a chip counts while it draws its pill: one that dropped it in a narrow table cell (style.css) is coloured words
    const isControl = el.matches(".btn, [role=tab], .seg > button")
      || (el.matches(".chip, [class*='-chip']") && (boxed || px(s.paddingLeft) > 0))
      || (/^inline-(flex|block|grid)$/.test(s.display) && boxed);
    if (isControl && text && s.whiteSpace !== "nowrap" && lineCount(el) >= 2 && !el.matches("[data-wrap]"))
      report("wrapped", el, `label on ${lineCount(el)} lines`);

    // hidden: a heading or a note (hint, subtitle, a version's note) cut to an ellipsis. Those are read, so they
    // wrap; a compact label (a rail's titles, a table cell, a chip) may end in an ellipsis, since hovering it shows
    // the rest (ui.js cutBox). Added 2026-10-31 after a fold's note could never be read in full.
    if (s.textOverflow === "ellipsis" && el.scrollWidth > el.clientWidth + 1 && (el.innerText || "").trim()
        && el.matches("h1, h2, h3, h4, .hint, [class*='-sub'], [class$='sub'], .vtext, [class*='-note'], [class*='desc']"))
      report("hidden", el, `${el.scrollWidth - el.clientWidth}px of a heading or note behind an ellipsis`);

    // cut: content hidden by its own box, with no ellipsis to say so
    if ((s.overflowX === "hidden" || s.overflowX === "clip") && el.scrollWidth > el.clientWidth + 1
        && s.textOverflow !== "ellipsis" && (el.innerText || "").trim())
      report("cut", el, `${el.scrollWidth - el.clientWidth}px of ${el.scrollWidth}px hidden on the right`);
    if ((s.overflowY === "hidden" || s.overflowY === "clip") && el.scrollHeight > el.clientHeight + 2
        && s.webkitLineClamp === "none" && !el.matches("details:not([open])") && (el.innerText || "").trim()
        && el.clientHeight > 0)
      report("cut", el, `${el.scrollHeight - el.clientHeight}px of ${el.scrollHeight}px hidden below`);

    // spills: its own text runs past its box, with nothing clipping it, over what is next to it
    if (text && s.overflowX === "visible" && el.scrollWidth > el.clientWidth + 2 && el.clientWidth > 0
        && !["inline", "contents"].includes(s.display))
      report("spills", el, `text runs ${el.scrollWidth - el.clientWidth}px past its box`);
    // ... or out of the bottom of a box that draws its edge (a button, a field, a chip), whose height is set:
    // what is inside it is no longer inside the line it draws (2026-12-15, 大纲 out of the outline strip)
    if (boxed && s.overflowY === "visible" && el.clientHeight > 0 && el.scrollHeight > el.clientHeight + 2
        && (el.innerText || "").trim() && !["inline", "contents"].includes(s.display) && !el.matches("details, [data-wrap]"))
      report("spills", el, `its text runs ${el.scrollHeight - el.clientHeight}px out of its bottom edge`);

    // scrolls sideways
    if ((s.overflowX === "auto" || s.overflowX === "scroll") && el.scrollWidth > el.clientWidth + 1
        && el.tagName !== "TEXTAREA" && el.tagName !== "INPUT" && !el.matches("[data-scrolls]"))   // [data-scrolls]: meant to (a board, a sized table)
      report("scrolls", el, `scrolls ${el.scrollWidth - el.clientWidth}px sideways`);

    // sticks out of its parent, painting over what is next to it
    const p = el.parentElement;
    if (p && p !== document.body && s.position !== "absolute" && s.position !== "fixed" && css(p).display !== "contents"
        && !p.matches("[data-scrolls]")) {   // what a sideways scroller holds runs past it on purpose
      const pb = p.getBoundingClientRect();
      const over = Math.max(b.right - pb.right, pb.left - b.left);
      if (over > 2 && pb.width > 0) report("sticks", el, `${Math.round(over)}px outside ${name(p)}`);
    }
  }

  // two controls on top of each other
  const controls = all.filter((el) => el.matches("button, a[href], input, textarea, [role=option], [role=tab], [contenteditable=true], .btn")
    && !el.closest(".float, .tip, .modal"));
  const vis = controls.map((el) => {
    const b = el.getBoundingClientRect(), c = clipOf(el);
    return { el, l: Math.max(b.left, c.l), t: Math.max(b.top, c.t), r: Math.min(b.right, c.r), b: Math.min(b.bottom, c.b) };
  });
  for (let i = 0; i < vis.length; i++) {
    for (let j = i + 1; j < vis.length; j++) {
      const a = vis[i], z = vis[j];
      if (a.el.contains(z.el) || z.el.contains(a.el)) continue;
      const w = Math.min(a.r, z.r) - Math.max(a.l, z.l), hgt = Math.min(a.b, z.b) - Math.max(a.t, z.t);
      if (w <= 2 || hgt <= 2) continue;
      let common = a.el.parentElement;
      while (common && !common.contains(z.el)) common = common.parentElement;
      if (floats(a.el, common) || floats(z.el, common)) continue;
      report("overlap", a.el, `${Math.round(w)}×${Math.round(hgt)}px under ${name(z.el)}`);
    }
  }

  for (const g of all) {
    if (!g.matches("svg.i")) continue;
    const w = g.getBoundingClientRect().width, b = g.closest("button, a[href]");
    if (!w) continue;
    const alone = b && !(b.innerText || "").trim() && b.querySelectorAll("svg").length === 1;
    if (w < 11.5 || (alone && w < 13.5)) report("tiny", b || g.parentElement, `its icon is ${w}px`);
    if (alone && b.getBoundingClientRect().height < 19.5) report("tiny", b, `only ${b.getBoundingClientRect().height}px high to press`);
  }

  if (document.documentElement.scrollWidth > innerWidth + 1)
    out.push({ kind: "scrolls", el: "the window", detail: `${document.documentElement.scrollWidth - innerWidth}px sideways` });
  return out;
}
