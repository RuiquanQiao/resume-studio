// Every pane that scrolls, scrolled so that its text passes what stands still over it: that (a close button, a sticky head) must have a ground of its own, or the text runs through it (Settings' close button, 2026-12-29).
// Returns the same [{kind, el, detail}] as layout_check.js.
async (opts) => {
  const out = [], seen = new Set();
  const shown = (el) => el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
  const label = (el) => el.id ? "#" + el.id : (el.className.baseVal ?? el.className) || el.tagName;
  const solid = (el, upTo) => {
    for (let n = el; n && n !== upTo && n !== document.documentElement; n = n.parentElement) {
      const s = getComputedStyle(n), m = s.backgroundColor.match(/[\d.]+/g) || [];
      if (s.backgroundImage !== "none" || (m.length && (m.length < 4 || +m[3] > .9))) return true;
    }
    return false;
  };
  const frame = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  // each piece that stands still, with the text that can pass under it brought there: a few scroll positions of their
  // own choosing would miss it, as the one line that reached the button did
  const look = async (pane) => {
    const texts = [], w = document.createTreeWalker(pane, NodeFilter.SHOW_TEXT);
    for (let n; (n = w.nextNode());) if (n.data.trim() && shown(n.parentElement)) texts.push(n);
    const boxes = (n) => { const r = document.createRange(); r.selectNodeContents(n); return [...r.getClientRects()]; };
    const at = texts.map((n) => [n, boxes(n)]), pb = pane.getBoundingClientRect(), from = pane.scrollTop, end = pane.scrollHeight - pane.clientHeight;
    const parts = [];
    for (const st of document.querySelectorAll("*")) {
      const pos = getComputedStyle(st).position;
      if ((pos !== "absolute" && pos !== "sticky" && pos !== "fixed") || st.contains(pane) || !shown(st) || opts.skip.some((x) => st.closest(x))) continue;
      if (pos === "absolute" && pane.contains(st)) continue;   // it goes along with the text
      for (const part of [st, ...st.querySelectorAll("svg, button")]) {
        if (part === st && !st.matches("button") && ![...st.childNodes].some((n) => n.nodeType === 3 && n.data.trim())) continue;
        const a = part.getBoundingClientRect();
        if (a.width && a.bottom > pb.top + 4 && a.top < pb.bottom - 4 && a.right > pb.left && a.left < pb.right) parts.push([st, part, a]);
      }
    }
    for (const [st, part, a] of parts) {
      let tries = 0;
      for (const [n, bs] of at) {
        const el = n.parentElement;
        if (!el || tries >= 2 || st.contains(el) || el.contains(st)) continue;
        const b = bs.find((x) => { const to = from + (x.top + x.bottom) / 2 - (a.top + a.bottom) / 2; return Math.min(a.right, x.right) - Math.max(a.left, x.left) >= 4 && to >= 0 && to <= end; });
        if (!b) continue;
        tries++;
        pane.scrollTop = from + (b.top + b.bottom) / 2 - (a.top + a.bottom) / 2;
        await frame();
        if (!part.isConnected || !n.isConnected) continue;
        const s = part.getBoundingClientRect();
        for (const c of boxes(n)) {
          const x0 = Math.max(s.left, c.left), x1 = Math.min(s.right, c.right), y0 = Math.max(s.top, c.top), y1 = Math.min(s.bottom, c.bottom);
          if (x1 - x0 < 4 || y1 - y0 < 5) continue;
          const hit = document.elementFromPoint((x0 + x1) / 2, (y0 + y1) / 2);
          const over = hit && (st.contains(hit) || el.contains(hit));
          if (!over) continue;
          let common = st; while (common && !common.contains(el)) common = common.parentElement;
          if (solid(hit, common)) continue;
          const key = label(st) + label(el);
          if (!seen.has(key)) { seen.add(key); out.push({ kind: "runs through", el: label(st), detail: `"${n.data.trim().slice(0, 30)}" shows through it once ${label(pane)} is scrolled` }); }
        }
      }
    }
    pane.scrollTop = from;
  };
  const front = [...document.querySelectorAll("[aria-modal=true]")].pop() || document;   // behind a dialog nothing scrolls
  const panes = [...front.querySelectorAll("*")].filter((e) => e.scrollHeight > e.clientHeight + 4 && e.clientHeight > 40 && /auto|scroll/.test(getComputedStyle(e).overflowY)
    && e.tagName !== "TEXTAREA" && shown(e) && !opts.skip.some((s) => e.closest(s)) && !e.closest(".cm-editor"));
  for (const p of panes) if (p.isConnected) await look(p);
  return out;
}
