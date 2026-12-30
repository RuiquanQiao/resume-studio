// Read a page the way Claude can act on it, and find the elements again afterwards.
// core/browser.py runs this in an isolated world of the page: the page's own scripts can't see it,
// and nothing is written into the page's DOM. The whole document is read, not just what is on screen.
//
// A snapshot is one line per thing worth knowing, in document order:
//   ## Experience                                  a heading
//   Software Engineer · Acme                       text
//   [12] button "Edit experience"                  something to act on, with its ref
//   [13] textbox "Title*" = "Engineer" maxlength=100
//   [14] select "Start month" = "Aug" options: Jan | Feb | …
//   === dialog "Edit experience" ===               an open dialog, up to "=== end dialog ==="
// A ref stays the same for an element as long as it is in the page, across snapshots.
(() => {
  if (globalThis.__rs) return;
  const S = { els: [null], refOf: new WeakMap() };

  const norm = (s) => String(s || "").replace(/\s+/g, " ").trim();
  const clip = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
  const q = (s) => JSON.stringify(s);
  const win = (el) => (el.ownerDocument && el.ownerDocument.defaultView) || window;
  const tag = (el) => el.tagName.toLowerCase();
  const role = (el) => (el.getAttribute("role") || "").toLowerCase();

  function refFor(el) {
    let r = S.refOf.get(el);
    if (!r) { r = S.els.length; S.els.push(el); S.refOf.set(el, r); }
    return r;
  }

  function shown(el) {
    if (el.getAttribute("aria-hidden") === "true" || el.hidden) return false;
    if (typeof el.checkVisibility === "function" && !el.checkVisibility({ checkVisibilityCSS: true })) return false;
    const cs = win(el).getComputedStyle(el);
    return cs.display !== "none" && cs.visibility !== "hidden";
  }

  // buttons and links a site hides until the mouse is over their row (BOSS直聘's 编辑 / 删除 under each entry):
  // a hidden part of the page holding only a few of them. A hidden form or dialog (fields, many buttons) isn't one.
  function hoverOnly(el) {
    if (el.getAttribute("aria-hidden") === "true" || el.hidden) return [];
    const cs = win(el).getComputedStyle(el);
    if (cs.display !== "none" && cs.visibility !== "hidden") return [];
    const all = [el, ...el.querySelectorAll("a,button,input,select,textarea,[role],[contenteditable]")].filter((c) => kind(c));
    if (!all.length || all.length > 6 || all.some((c) => !["button", "link", "menuitem"].includes(kind(c)))) return [];
    return all;
  }

  const TEXT_INPUTS =new Set(["", "text", "email", "url", "tel", "number", "search", "password", "date", "month"]);

  // what kind of control this is, or "" for anything else
  function kind(el) {
    const t = tag(el), r = role(el);
    if (t === "input") {
      const type = (el.getAttribute("type") || "").toLowerCase();
      if (type === "hidden") return "";
      if (type === "checkbox") return "checkbox";
      if (type === "radio") return "radio";
      if (type === "file") return "file";
      if (["button", "submit", "reset", "image"].includes(type)) return "button";
      if (TEXT_INPUTS.has(type)) return r === "combobox" ? "combobox" : "textbox";
      return "textbox";
    }
    if (t === "textarea") return "textbox";
    if (t === "select") return "select";
    if (t === "button" || t === "summary") return "button";
    if (t === "a" && el.hasAttribute("href")) return "link";
    if (["button", "link", "checkbox", "radio", "switch", "tab", "option", "menuitem", "menuitemcheckbox",
      "menuitemradio", "combobox", "textbox", "searchbox", "slider", "spinbutton", "treeitem"].includes(r)) return r === "searchbox" ? "textbox" : r;
    if (el.isContentEditable && !(el.parentElement && el.parentElement.isContentEditable)) return "textbox";
    return "";
  }

  // a div or span the site made clickable (its own click handler): the pointer cursor gives it away
  function clickable(el) {
    if (!el.parentElement) return false;
    const cs = win(el).getComputedStyle(el);
    if (cs.cursor !== "pointer") return false;
    return win(el).getComputedStyle(el.parentElement).cursor !== "pointer";
  }

  function labelText(el) {
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      const doc = el.ownerDocument;
      const s = norm(by.split(/\s+/).map((id) => { const x = doc.getElementById(id); return x ? x.innerText || x.textContent : ""; }).join(" "));
      if (s) return s;
    }
    const aria = norm(el.getAttribute("aria-label"));
    if (aria) return aria;
    if (el.labels && el.labels.length) {
      const s = norm([...el.labels].map((l) => l.innerText || l.textContent).join(" "));
      if (s) return s;
    }
    return "";
  }

  function name(el, k) {
    const l = labelText(el);
    if (l) return l;
    if (["textbox", "select", "combobox", "file", "checkbox", "radio"].includes(k)) {
      const ph = norm(el.getAttribute("placeholder") || el.getAttribute("title") || el.getAttribute("name"));
      if (ph) return ph;
    }
    if (tag(el) === "input" && el.value && k === "button") return norm(el.value);
    const img = el.querySelector && el.querySelector("img[alt]");
    const text = norm(el.innerText || el.textContent);
    return text || norm(el.getAttribute("title")) || (img ? norm(img.getAttribute("alt")) : "");
  }

  function valueOf(el) {
    const t = tag(el);
    if (t === "select") return el.selectedIndex >= 0 ? norm(el.options[el.selectedIndex].text) : "";
    if (t === "input" || t === "textarea") return String(el.value || "");
    if (el.isContentEditable) return String(el.innerText || "").replace(/\n$/, "");
    return norm(el.getAttribute("aria-valuetext") || el.getAttribute("aria-valuenow") || "");
  }

  function describe(el, k) {
    const r = refFor(el);
    let s = `[${r}] ${k} ${q(clip(name(el, k), 120))}`;
    if (k === "textbox" || k === "combobox") {
      const v = valueOf(el);
      if (v) s += " = " + q(clip(v, 4000));
      const max = el.getAttribute("maxlength");
      if (max && Number(max) > 0) s += ` maxlength=${max}`;
      if (tag(el) === "textarea" || el.isContentEditable) s += " multiline";
    } else if (k === "select") {
      s += " = " + q(valueOf(el));
      const opts = [...el.options].map((o) => norm(o.text)).filter(Boolean);
      s += opts.length > 40 ? ` options(${opts.length}): ${opts.slice(0, 12).join(" | ")} | … | ${opts.slice(-6).join(" | ")}` : ` options: ${opts.join(" | ")}`;
    } else if (k === "checkbox" || k === "radio" || k === "switch") {
      const on = el.checked === true || el.getAttribute("aria-checked") === "true";
      s += on ? " [checked]" : " [unchecked]";
    } else if (k === "link") {
      const href = el.getAttribute("href") || "";
      if (href && !href.startsWith("javascript:")) s += " -> " + clip(href, 160);
    } else if (k === "tab" || k === "option" || k.startsWith("menuitem")) {
      if (el.getAttribute("aria-selected") === "true") s += " [selected]";
    }
    if (el.getAttribute("aria-expanded") === "true") s += " [expanded]";
    if (el.disabled || el.getAttribute("aria-disabled") === "true") s += " [disabled]";
    if (el.required || el.getAttribute("aria-required") === "true") s += " [required]";
    if (el.readOnly) s += " [readonly]";
    if (el.getAttribute("aria-invalid") === "true") s += " [invalid]";
    return s;
  }

  const BLOCK = new Set(["block", "flex", "grid", "list-item", "table", "table-row", "table-cell", "flow-root", "table-caption"]);

  function snapshot(rootRef, maxChars) {
    const out = [];
    let line = [], size = 0, cut = false;
    const flush = () => {
      const s = norm(line.join(" "));
      line = [];
      if (s && out[out.length - 1] !== s) push(s);
    };
    const push = (s) => {
      if (cut) return;
      if (size + s.length > maxChars) { cut = true; return; }
      out.push(s); size += s.length + 1;
    };

    function walk(node) {
      if (cut) return;
      if (node.nodeType === 3) { if (node.nodeValue.trim()) line.push(node.nodeValue); return; }
      if (node.nodeType !== 1) return;
      const el = node, t = tag(el);
      if (["script", "style", "noscript", "template", "svg", "head", "meta", "link"].includes(t)) return;
      if (!shown(el)) {
        const hov = hoverOnly(el);
        if (hov.length) { flush(); for (const c of hov) push("  " + describe(c, kind(c)) + " (shows on hover)"); }
        // an upload button's real file field is hidden behind it, nearly always: listed, since `upload` sets it directly
        // (a HotJob site's 上传简历, 2026-12-17: the AI saw only the button and thought nothing could be uploaded)
        const files = t === "input" ? (kind(el) === "file" ? [el] : []) : [...el.querySelectorAll("input[type=file]")];
        if (files.length) { flush(); for (const c of files) push("  " + describe(c, "file") + " (hidden: `upload` sets it directly)"); }
        return;
      }
      const cs = win(el).getComputedStyle(el);
      const block = BLOCK.has(cs.display) || t === "br";
      const r = role(el);
      const isDialog = r === "dialog" || r === "alertdialog" || (t === "dialog" && el.open);
      const head = /^h[1-6]$/.test(t) ? Number(t[1]) : r === "heading" ? Number(el.getAttribute("aria-level") || 2) : 0;
      let k = kind(el);
      if (!k && clickable(el) && norm(el.innerText).length <= 80 && norm(el.innerText)) k = "clickable";

      if (isDialog) { flush(); push(`=== dialog ${q(clip(name(el, "dialog"), 80))} ===`); }
      if (head) {
        flush();
        const txt = norm(el.innerText || el.textContent);
        if (txt) push("#".repeat(Math.min(head, 6)) + " " + clip(txt, 200));
        if (!el.querySelector("a,button,input,select,textarea,[role],[contenteditable]")) return;
      } else if (k) {
        flush();
        push(describe(el, k));
        // a control is one line; a link or button wrapping a whole card still has its text read
        const long = norm(el.innerText).length > 150;
        if (!long || ["textbox", "select", "combobox"].includes(k)) {
          if (t === "label" || !el.children.length) return;
          // keep looking for controls inside (a link around a card with an edit button)
          for (const c of el.querySelectorAll("a[href],button,input,select,textarea,[role=button],[role=checkbox],[contenteditable=true]")) {
            if (c !== el && shown(c) && kind(c)) push("  " + describe(c, kind(c)));
          }
          return;
        }
      } else if (block) {
        flush();
        if (t === "li") line.push("•");
      }

      if (t === "iframe") {
        flush();
        let doc = null;
        try { doc = el.contentDocument; } catch (_) { doc = null; }
        if (doc && doc.body) { push(`--- frame ${q(clip(el.title || el.name || el.src || "", 80))} ---`); walk(doc.body); flush(); push("--- end frame ---"); }
        else push(`(a frame from another site is not read: ${clip(el.src || "", 100)})`);
        return;
      }
      if (el.shadowRoot) for (const c of el.shadowRoot.childNodes) walk(c);
      for (const c of el.childNodes) walk(c);
      if (block || head) flush();
      if (isDialog) { flush(); push("=== end dialog ==="); }
    }

    let root = document.body;
    if (rootRef === "dialog") {
      const ds = [...document.querySelectorAll("[role=dialog],[role=alertdialog],dialog[open]")].filter(shown);
      root = ds[ds.length - 1] || null;
      if (!root) return { lines: ["(no dialog is open)"], truncated: false };
    } else if (rootRef) {
      root = S.els[Number(rootRef)];
      if (!root || !root.isConnected) throw new Error(`ref ${rootRef} is gone; take a new snapshot`);
    }
    walk(root);
    flush();
    return { lines: out, truncated: cut };
  }

  function el(ref) {
    const e = S.els[Number(ref)];
    if (!e || !e.isConnected) throw new Error(`ref ${ref} is not on the page any more; take a new snapshot`);
    return e;
  }

  // where to click: the element's centre in the top page's coordinates, scrolled into view first
  function point(ref) {
    const e = el(ref);
    e.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    let r = e.getBoundingClientRect();
    if (r.width === 0 && r.height === 0 && e.parentElement) r = e.parentElement.getBoundingClientRect();
    let x = r.left + r.width / 2, y = r.top + r.height / 2;
    let w = win(e), probe = w.document.elementFromPoint(x, y);
    const covered = probe && probe !== e && !e.contains(probe) && !(probe.contains && probe.contains(e)) ? describeShort(probe) : "";
    while (w !== w.top && w.frameElement) {   // inside a same-site frame: add the frame's offset
      const fr = w.frameElement.getBoundingClientRect();
      x += fr.left; y += fr.top; w = w.parent;
    }
    return { x, y, covered };
  }

  // a control that shows only on hover: where to put the mouse (the nearest part of the page that is shown),
  // or null when it is shown already
  function hoverPoint(ref) {
    const e = el(ref);
    if (shown(e) && e.getBoundingClientRect().width > 0) return null;
    let a = e.parentElement;
    while (a && !shown(a)) a = a.parentElement;
    if (!a) throw new Error(`ref ${ref} is hidden and nothing around it is shown`);
    a.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    const r = a.getBoundingClientRect();
    let x = r.left + Math.min(r.width / 2, 40), y = r.top + Math.min(r.height / 2, 20), w = win(a);
    while (w !== w.top && w.frameElement) {
      const fr = w.frameElement.getBoundingClientRect();
      x += fr.left; y += fr.top; w = w.parent;
    }
    return { x, y };
  }

  const isShown = (ref) => { const e = el(ref); return shown(e) && e.getBoundingClientRect().width > 0; };

  function describeShort(e) {
    const k = kind(e) || tag(e);
    return `${k} ${q(clip(name(e, k), 60))}`;
  }

  function focus(ref) {
    const e = el(ref);
    e.scrollIntoView({ block: "center", behavior: "instant" });
    e.focus();
    if ((tag(e) === "input" || tag(e) === "textarea") && typeof e.select === "function") {
      try { e.select(); } catch (_) { /* some input types can't be selected */ }
    }
    return { focused: e.ownerDocument.activeElement === e || e.contains(e.ownerDocument.activeElement) };
  }

  // move the focus out of a field, as a person does by going on to the next one: many sites take a field's text
  // into what they save only on blur (a HotJob site's 项目描述 did, 2026-12-17), so text left in focus is never saved
  function leave(ref) {
    const e = el(ref);
    const d = e.ownerDocument;
    const a = d.activeElement;
    if (a && a !== d.body && (a === e || e.contains(a))) a.blur();
    return { left: !(d.activeElement === e || e.contains(d.activeElement)) };
  }

  // a native <select>: pick the option by its text (or value), the way the site's own code hears it
  function choose(ref, wanted) {
    const e = el(ref);
    if (tag(e) !== "select") throw new Error(`ref ${ref} is not a native select; click it and pick the option instead`);
    const w = norm(wanted).toLowerCase();
    const opt = [...e.options].find((o) => norm(o.text).toLowerCase() === w || o.value.toLowerCase() === w)
      || [...e.options].find((o) => norm(o.text).toLowerCase().includes(w));
    if (!opt) throw new Error(`no option ${q(wanted)}; the options are: ${[...e.options].map((o) => norm(o.text)).join(" | ")}`);
    const setter = Object.getOwnPropertyDescriptor(win(e).HTMLSelectElement.prototype, "value").set;
    setter.call(e, opt.value);
    e.dispatchEvent(new (win(e).Event)("input", { bubbles: true }));
    e.dispatchEvent(new (win(e).Event)("change", { bubbles: true }));
    return { value: norm(opt.text) };
  }

  function read(ref) {
    const e = el(ref);
    const k = kind(e) || "element";
    return { line: describe(e, k), value: valueOf(e) };
  }

  // what an action is about to touch, in words a person reads in the chat: `button "Add position"`
  function target(ref) {
    const e = el(ref);
    const k = kind(e) || tag(e);
    return `${k} ${q(clip(name(e, k), 80))}`;
  }

  // ---- what a recorded write recipe finds things by (autofill/recipe.py): a control's role and its label or text,
  // never a class name. `spec`: {within: "dialog" | "page", kinds: [...], name: "Edit" or "/regex/i", near: [texts]}.
  // `near`: the item it belongs to, by the item's own text (its title, its company): of the controls that match,
  // the one whose nearest part of the page holding every one of those texts is smallest. Two equally near: ambiguous.
  const bare = (s) => norm(s).toLowerCase().replace(/[\s*:：]+$/u, "").replace(/^[\s*]+/u, "");
  function nameOk(got, want) {
    const m = /^\/(.*)\/([a-z]*)$/s.exec(want || "");
    if (m) { try { return new RegExp(m[1], m[2].replace(/[^imsu]/g, "")).test(norm(got)); } catch (_) { return false; } }
    return bare(got) === bare(want);
  }
  function rootOf(within) {
    if (within !== "dialog") return document.body;
    const ds = [...document.querySelectorAll("[role=dialog],[role=alertdialog],dialog[open]")].filter(shown);
    return ds[ds.length - 1] || null;
  }
  // shown, or a button that shows when the mouse is over its row (click() puts the mouse there first)
  function reachable(e) {
    if (shown(e)) return true;
    let a = e;
    while (a && a !== document.body) { if (!shown(a)) return hoverOnly(a).includes(e); a = a.parentElement; }
    return false;
  }
  const secret = (e) => (tag(e) === "input" && (e.getAttribute("type") || "").toLowerCase() === "password")
    || /password|passcode|密码|验证码|verification|one-time|otp\b|短信码/i.test(name(e, kind(e)) + " " + (e.getAttribute("autocomplete") || ""));
  function find(spec) {
    const root = rootOf(spec.within);
    if (!root) return { error: "no dialog is open", count: 0 };
    const kinds = spec.kinds && spec.kinds.length ? spec.kinds : null;
    const all = [...root.querySelectorAll("*")].filter((e) => {
      let k = kind(e);
      if (!k && clickable(e) && norm(e.innerText).length <= 80 && norm(e.innerText)) k = "clickable";
      return k && (!kinds || kinds.includes(k)) && reachable(e) && nameOk(name(e, k), spec.name);
    });
    // a label wrapping its own control (or a clickable div around a button) counts once: the innermost
    let hits = all.filter((e) => !all.some((o) => o !== e && e.contains(o)));
    const seen = () => [...new Set([...root.querySelectorAll("a,button,input,select,textarea,[role]")]
      .filter((e) => kind(e) && shown(e)).map((e) => kind(e) + " " + q(clip(name(e, kind(e)), 40))))].slice(0, 25);
    if (!hits.length) return { error: "not found", count: 0, seen: seen() };
    const near = (spec.near || []).map(norm).filter(Boolean);
    if (near.length) {
      const scored = hits.map((e) => {
        let a = e;
        while (a && !near.every((t) => norm(a.innerText || a.textContent).includes(t))) a = a.parentElement;
        return { e, box: a, size: a ? norm(a.innerText || a.textContent).length : Infinity };
      }).filter((x) => x.box);
      if (!scored.length) return { error: "no item shows " + near.map(q).join(" and "), count: 0 };
      const best = Math.min(...scored.map((x) => x.size));
      const top = scored.filter((x) => x.size === best);
      const boxes = new Set(top.map((x) => x.box));
      if (boxes.size > 1 || top.length > 1) return { error: "more than one item shows " + near.map(q).join(" and "), count: top.length };
      hits = [top[0].e];
    } else if (hits.length > 1) {
      // the same control twice (a toolbar and a footer): the first one shown; different controls: ambiguous
      const vis = hits.filter(shown);
      if (vis.length !== 1 && new Set(hits.map((e) => e.outerHTML)).size > 1) return { error: "more than one matches", count: hits.length };
      hits = [vis[0] || hits[0]];
    }
    const e = hits[0], k = kind(e) || "clickable";
    return { ref: refFor(e), kind: k, name: name(e, k), secret: secret(e), tag: tag(e),
      checked: e.checked === true || e.getAttribute("aria-checked") === "true" };
  }
  // the cells of a picker drawn with no roles at all (Element UI's and Ant Design's date panels, a custom dropdown:
  // 国聘's 开始时间, 2026-11-16): the topmost floating layer (fixed or absolute, the highest z-index, not a dialog),
  // its small texts, innermost, not disabled
  function layerCells(skip) {
    const z = (e) => { const v = parseInt(win(e).getComputedStyle(e).zIndex, 10); return Number.isFinite(v) ? v : 0; };
    const layers = [...document.body.querySelectorAll("*")].filter((e) => {
      const cs = win(e).getComputedStyle(e);
      if (cs.position !== "fixed" && cs.position !== "absolute") return false;
      if (!shown(e) || (skip && (e.contains(skip) || skip.contains(e)))) return false;
      if (["dialog", "alertdialog"].includes(role(e)) || e.querySelector("[role=dialog],[role=alertdialog],dialog")) return false;
      const r = e.getBoundingClientRect();
      if (r.width < 60 || r.height < 40) return false;
      for (let a = e; a && a !== document.body; a = a.parentElement) if (z(a) > 0) return true;   // stacked above the page
      return false;
    });
    const cellsOf = (layer) => [...layer.querySelectorAll("*")].filter((e) => {
      const s = norm(e.innerText || e.textContent);
      if (!s || s.length > 20 || !shown(e)) return false;
      if ([...e.children].some((c) => norm(c.innerText || c.textContent) === s)) return false;   // the innermost
      if (e.closest("[aria-disabled=true],[disabled]") || /(^|[\s_-])(is-)?disabled\b/i.test(String(e.className || "")) ||
        /(^|[\s_-])(is-)?disabled\b/i.test(String((e.closest("td,li") || {}).className || ""))) return false;
      return true;
    });
    // the innermost layer that holds choices: a dropdown drawn inside a plain floating form, not the whole form
    const all = layers.map((e) => ({ e, cells: cellsOf(e) })).filter((x) => x.cells.length >= 2);
    const inner = all.filter((x) => !all.some((o) => o !== x && x.e.contains(o.e)));
    if (!inner.length) return [];
    const top = (x) => { let m = 0; for (let a = x.e; a && a !== document.body; a = a.parentElement) m = Math.max(m, z(a)); return m; };
    inner.sort((a, b) => top(b) - top(a));
    return inner.filter((x) => top(x) === top(inner[0])).pop().cells;   // equal: the last drawn
  }
  // the choices a picker shows now: what is in an open list (options, menu items, tree items, grid cells), else
  // any small shown thing the site made clickable. {texts, ref of the one whose text is `want`}
  function options(want, exclude) {
    const skip = exclude ? S.els[Number(exclude)] : null;
    const pick = (els) => els.filter((e) => shown(e) && e !== skip && !(skip && skip.contains(e)) && norm(e.innerText || e.textContent));
    let els = pick([...document.querySelectorAll("[role=option],[role=menuitem],[role=menuitemradio],[role=treeitem],[role=gridcell]")]);
    if (!els.length) {
      els = pick([...document.querySelectorAll("[role=listbox] *,[role=menu] *,[role=tree] *,[role=grid] *")]
        .filter((e) => (kind(e) || clickable(e) || ["li", "td"].includes(tag(e))) && norm(e.innerText).length <= 80));
    }
    if (!els.length) els = pick(layerCells(skip));
    const texts = [...new Set(els.map((e) => norm(e.innerText || e.textContent)))];
    const hit = want == null ? null : els.find((e) => bare(e.innerText || e.textContent) === bare(want));
    return { texts: texts.slice(0, 60), count: texts.length, ref: hit ? refFor(hit) : null };
  }
  function focused() {
    let a = document.activeElement;
    while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
    return a && a !== document.body && kind(a) ? { ref: refFor(a), kind: kind(a), secret: secret(a) } : null;
  }
  const dialogs = () => [...document.querySelectorAll("[role=dialog],[role=alertdialog],dialog[open]")].filter(shown)
    .map((d) => ({ name: name(d, "dialog"), alerts: [...d.querySelectorAll("[role=alert],[aria-invalid=true]")]
      .map((x) => tag(x) === "input" || tag(x) === "textarea" ? "invalid: " + name(x, kind(x)) : norm(x.innerText)).filter(Boolean) }));

  // what a recorded read route's script gets (autofill): reading helpers; the script only reads, apart
  // from opening "see more" and scrolling so that lazy lists load
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const helpers = {
    sleep,
    text: (e) => (e ? String(e.innerText || e.textContent || "").replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim() : ""),
    all: (sel, root = document) => [...root.querySelectorAll(sel)],
    one: (sel, root = document) => root.querySelector(sel),
    async waitFor(sel, ms = 10000) {
      const end = Date.now() + ms;
      while (Date.now() < end) { const e = document.querySelector(sel); if (e) return e; await sleep(200); }
      return null;
    },
    async scrollToEnd(rounds = 10) {
      let h = -1;
      for (let i = 0; i < rounds && document.documentElement.scrollHeight !== h; i++) {
        h = document.documentElement.scrollHeight;
        window.scrollTo(0, h);
        await sleep(500);
      }
      window.scrollTo(0, 0);
    },
    // the part of the page under a heading whose text matches (a string or a RegExp)
    section(heading, root = document) {
      const ok = (s) => (heading instanceof RegExp ? heading.test(s) : norm(s).toLowerCase() === String(heading).toLowerCase());
      const hd = [...root.querySelectorAll("h1,h2,h3,h4,[role=heading]")].find((x) => ok(norm(x.innerText || x.textContent)));
      return hd ? hd.closest("section") || hd.parentElement : null;
    },
  };

  globalThis.__rs = { snapshot, point, hoverPoint, isShown, focus, leave, choose, read, el, target, helpers, find, options, focused, dialogs, kind: (ref) => kind(el(ref)), rich: (ref) => !!el(ref).isContentEditable };
})();
