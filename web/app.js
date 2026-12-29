// Resume Studio front end. No build step: plain DOM + fetch + EventSource.
// resume.yaml on disk is the source of truth; this page keeps a draft of the
// item being edited, autosaves it, and follows changes made by Claude.
"use strict";

// ================================================================ helpers
const clone = (x) => JSON.parse(JSON.stringify(x ?? null));
// resume languages (S.resume_langs from resume/langs.py): a code's own name, and a short form for toggles
const SHORT_LANG = { en: "EN", zh: "中文", "zh-TW": "繁中", ja: "日本語", ko: "한국어" };
const langInfo = (code) => ((S && S.resume_langs) || []).find((l) => l.code === code) || { code, name: code, cjk: false };
const langName = (code) => langInfo(code).name;
const langShort = (code) => SHORT_LANG[code] || String(code).toUpperCase();

// h(), icon(), $ and the custom controls live in ui.js

// the answer the page asked for in its <head> (index.html), once: the first look of the page takes it
function early(url) {
  const r = window.EARLY && EARLY[url];
  if (r) delete EARLY[url];
  return r ? r.catch(() => null) : null;
}

let leaving = false;   // the page is going (reload, close): what is saved now must outlive it
async function api(method, url, body) {
  const text = body ? JSON.stringify(body) : undefined;
  let r = method === "GET" && await early(url);
  if (!r) {
    const send = (keepalive) => fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: text, keepalive });
    // the browser takes 64 KB of such saves at most; over it, sent the usual way, which mostly arrives too
    try { r = await (leaving && (!text || text.length < 20000) ? send(true).catch(() => send(false)) : send(false)); }
    catch (_) { throw new Error(t("Resume Studio's background service cannot be reached. Make sure it is running, then try again.")); }   // not the browser's "Failed to fetch"
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = new Error(data.error || r.statusText);
    e.status = r.status;
    e.data = data.data;
    throw e;
  }
  return data;
}

function toast(msg, { ms = 2800, action = null, warn = false } = {}) {
  const el = $("#toast");
  el.replaceChildren(h("span", null, msg));
  el.classList.toggle("warn", warn);
  if (action) el.append(h("button", { class: "btn sm", onclick: () => { el.classList.remove("show"); action.fn(); } }, action.label));
  el.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove("show"), ms);
}

function store(key, val) {
  try {
    if (val === undefined) return localStorage.getItem("rs:" + key);
    if (val === null) localStorage.removeItem("rs:" + key);
    else localStorage.setItem("rs:" + key, val);
  } catch (_) { return null; }
  return null;
}

// promise-based dialogs (prettier than prompt/confirm and they work in every webview)
// `optional`: an empty input is an answer too ("" rather than null, which is cancel); `message` may be a node
// `max`: the longest input it takes
function modal({ title, message = "", input = null, placeholder = "", max = null, ok = t("OK"), danger = false, optional = false }) {
  return new Promise((resolve) => {
    const root = $("#modal-root");
    const field = input !== null ? h("input", { value: input, "aria-label": title, placeholder, spellcheck: "false", maxlength: max || (optional ? 300 : null) }) : null;
    const need = field && !optional ? h("p", { class: "modal-need hidden", role: "alert" }, t("This field cannot be empty")) : null;
    const close = (val) => { root.replaceChildren(); document.removeEventListener("keydown", onKey, true); resolve(val); };
    const done = () => {
      if (need && !field.value.trim()) { need.classList.remove("hidden"); field.setAttribute("aria-invalid", "true"); field.focus(); return; }   // said, rather than closed as if saved
      close(field ? field.value.trim() : true);
    };
    // a dialog that destroys something opens on Cancel, and Enter answers with the focused button (Cancel, a button in
    // the message): a stray Enter never deletes (the destructive one is pressed on purpose, or tabbed to)
    const onKey = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(field ? null : false); }
      if (e.key === "Enter" && !e.isComposing && !dialogButton(e)) {
        e.preventDefault();
        if (danger && !field) close(false); else done();
      }
    };
    const okBtn = h("button", { class: "btn " + (danger ? "danger-soft" : "primary"), onclick: done }, ok);
    const cancelBtn = h("button", { class: "btn", onclick: () => close(field ? null : false) }, t("Cancel"));
    document.addEventListener("keydown", onKey, true);
    root.replaceChildren(h("div", { class: "modal-back", onmousedown: besideDialog(() => close(field ? null : false)) },
      h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title },
        h("h3", null, title), message && (message instanceof Node ? message : h("p", null, message)), field, need,
        h("div", { class: "acts" }, cancelBtn, okBtn))));
    setTimeout(() => (field || (danger ? cancelBtn : okBtn)).focus(), 0);
    if (field) field.select();
    if (need) field.addEventListener("input", () => { need.classList.add("hidden"); field.removeAttribute("aria-invalid"); });
  });
}

// ---- small, safe markdown for chat replies, the plan and reports ----
function esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
// a web address written in a sentence ends before the sentence's own punctuation, and before a bracket it didn't open
function mdUrlEnd(url) {
  const cut = url.search(/&(?:quot|#39|lt|gt);/);
  if (cut >= 0) url = url.slice(0, cut);
  for (;;) {
    const c = url.slice(-1), n = (x) => url.split(x).length;
    if (url.endsWith("&amp;")) url = url.slice(0, -5);
    else if (".,;:!?*~_".includes(c) || (c === ")" && n(")") > n("(")) || (c === "]" && n("]") > n("["))) url = url.slice(0, -1);
    else return url.length;
  }
}
function mdInline(s) {
  const kept = [];   // finished pieces (code, links), out of the way of the marks looked for after them
  const keep = (html) => { kept.push(html); return `\u0000${kept.length - 1}\u0000`; };
  const link = (url, label) => keep(`<a href="${url}" data-ext>`) + (/https?:\/\//.test(label) ? keep(label) : label) + keep("</a>");
  s = esc(s).replace(/`([^`\n]+)`/g, (_, c) => keep(`<code>${c}</code>`))
    .replace(/\[([^\]\n]+)\]\(((?:[^()\n]|\([^()\n]*\))+)\)/g, (all, label, to) => {
      const at = to.replace(/\s+&quot;.*&quot;\s*$/, "").replace(/^&lt;(.*)&gt;$/, "$1").trim();
      if (/^https?:\/\/\S+$/.test(at)) return link(at, label);
      // a file on this computer: its name, the path in its tip
      return /^[^\s*|]*[\\/][^*|]*$|^[^\s*|]+\.[a-zA-Z0-9]{1,8}(?:[:#][\w-]+)*$/.test(at) ? keep(`<span class="md-path" data-tip="${at}">`) + label + keep("</span>") : all;
    })
    // a bare web address is a link too (not one already inside a link)
    .replace(/(^|[^"'>=\w/\u0000])(https?:\/\/[^\s<>"'（）「」《》，。；：！？、\u0000]+)/g, (_, pre, url) => {
      const n = mdUrlEnd(url);
      return pre + link(url.slice(0, n), keep(url.slice(0, n))) + url.slice(n);
    })
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|\W)__(?=[^\s_])(.*?[^\s_])__(?!\w)/g, "$1<strong>$2</strong>")
    .replace(/(^|[^*\w])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>")
    .replace(/(^|\W)_(?=[^\s_])([^_\n]*[^\s_])_(?!\w)/g, "$1<em>$2</em>")   // not the _ inside a snake_case name
    .replace(/~~(?=\S)(.+?)~~/g, "<del>$1</del>");
  while (s.includes("\u0000")) s = s.replace(/\u0000(\d+)\u0000/g, (_, i) => kept[i]);
  return s;
}
// a code block as Claude Code shows it: its language and a copy button above the code
function mdCode(lang, code) {
  return `<div class="code-block"><div class="cb-head"><span class="cb-lang">${esc(lang)}</span>`
    + `<button type="button" class="btn sm ghost cb-copy" data-copy-code>${esc(t("Copy"))}</button></div>`
    + `<pre><code>${esc(code)}</code></pre></div>`;
}
const MD_FENCE = /^\s*(`{3,}(?=[^`]*$)|~{3,})\s*(.*?)\s*$/;      // studyplan/store.py counts the plan's boxes by the same rules
const MD_ITEM = /^(\s*)([-*•]|\d+[.)])\s+/;
// `tasks`: "- [ ]" is a checkbox (off inside a quote, where the plan has none to tick)
function mdBlocks(text, tasks = true) {
  const lines = text.split("\n");
  const out = [];
  let i = 0;
  const isTableSep = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
  const cells = (l) => l.trim().replace(/\\\|/g, "\u0001").replace(/^\||\|$/g, "").split("|").map((c) => mdInline(c.trim().replace(/\u0001/g, "|")));
  const isRule = (l) => /^\s*([-*_])(\s*\1){2,}\s*$/.test(l);
  const isTable = (k) => lines[k].includes("|") && k + 1 < lines.length && isTableSep(lines[k + 1]);
  const indentOf = (l) => l.match(/^\s*/)[0].length;
  const starts = (k) => MD_FENCE.test(lines[k]) || isRule(lines[k]) || /^(#{1,6}\s|\s*>)/.test(lines[k]) || MD_ITEM.test(lines[k]) || isTable(k);
  // the lines of the code block that opens here, its fences first and last (one still being written runs to the end)
  let closed = false;
  const fenced = () => {
    const m = lines[i].match(MD_FENCE), end = new RegExp(`^\\s*${m[1][0]}{${m[1].length},}\\s*$`), from = i++;
    while (i < lines.length && !end.test(lines[i])) i++;
    closed = i < lines.length;
    if (closed) i++;
    return lines.slice(from, i);
  };
  // A list: its items start at the same indent; blank lines between them don't end it. What is indented under an
  // item (a deeper list, a paragraph, a code block) belongs to the item.
  const list = () => {
    const [, pad, mark] = lines[i].match(MD_ITEM), indent = pad.length, ordered = /\d/.test(mark);
    const isNext = (k) => { const m = k < lines.length && lines[k].match(MD_ITEM); return !!m && m[1].length === indent && /\d/.test(m[2]) === ordered && !isRule(lines[k]); };
    const items = [];
    while (isNext(i)) {
      const lead = lines[i].match(MD_ITEM)[0].length;
      let item = lines[i++].slice(lead);
      while (i < lines.length && lines[i].trim() && indentOf(lines[i]) > indent && !starts(i)) item += " " + lines[i++].trim();
      const body = [];
      while (i < lines.length) {
        let k = i;
        while (k < lines.length && !lines[k].trim()) k++;
        if (k === lines.length || indentOf(lines[k]) <= indent) break;
        while (i < k) { body.push(""); i++; }
        body.push(...(MD_FENCE.test(lines[i]) ? fenced() : [lines[i++]]));
      }
      const inside = body.length ? mdBlocks(body.map((l) => l.slice(Math.min(indentOf(l), lead))).join("\n"), tasks) : "";
      const task = tasks && /^\[([ xX])\](\s+|$)/.exec(item);   // - [ ] / - [x]: a checkbox (the plan ticks it, docs/PLAN.md)
      items.push(task ? `<li class="task"><span class="check${task[1] === " " ? "" : " on"}" role="checkbox" aria-checked="${task[1] !== " "}"></span><span>${mdInline(item.slice(task[0].length))}${inside}</span></li>`
        : `<li>${mdInline(item)}${inside}</li>`);
      let k = i;
      while (k < lines.length && !lines[k].trim()) k++;
      if (isNext(k)) i = k;
    }
    const from = parseInt(mark, 10);
    return ordered ? `<ol${from === 1 ? "" : ` start="${from}"`}>${items.join("")}</ol>` : `<ul>${items.join("")}</ul>`;
  };
  while (i < lines.length) {
    const l = lines[i];
    if (!l.trim()) { i++; continue; }
    let m;
    if ((m = l.match(MD_FENCE))) {
      const pad = indentOf(l), code = fenced().slice(1);
      if (closed) code.pop();
      out.push(mdCode(m[2], code.map((x) => x.slice(Math.min(indentOf(x), pad))).join("\n").replace(/\n$/, "")));
      continue;
    }
    if (isRule(l)) { out.push("<hr>"); i++; continue; }
    if ((m = l.match(/^(#{1,6})\s+(.*)/))) { out.push(`<h${m[1].length}>${mdInline(m[2])}</h${m[1].length}>`); i++; continue; }
    if (isTable(i)) {
      const head = cells(l); i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) rows.push(cells(lines[i++]));
      out.push(`<table><thead><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
      continue;
    }
    if (MD_ITEM.test(l)) { out.push(list()); continue; }
    if (/^\s*>/.test(l)) {
      const q = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) q.push(lines[i++].replace(/^\s*>\s?/, ""));
      out.push(`<blockquote>${mdBlocks(q.join("\n"), false)}</blockquote>`);
      continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && (!para.length || !starts(i))) para.push(lines[i++]);
    out.push(`<p>${para.map(mdInline).join("<br>")}</p>`);
  }
  return out.join("");
}
const md = (src) => mdBlocks(String(src || ""));
document.addEventListener("click", (e) => {
  const b = e.target.closest && e.target.closest("[data-copy-code]");
  if (!b) return;
  const code = b.closest(".code-block").querySelector("code").textContent;
  navigator.clipboard.writeText(code).then(() => {
    b.textContent = t("Copied");
    setTimeout(() => { b.textContent = t("Copy"); }, 1500);
  }, () => toast(t("Copy failed")));
});

// ================================================================ state
let S = null; // last server state
const ui = {
  subsetId: null,
  sel: { kind: "profile", id: null },
  eds: new Map(),   // "kind:id" -> the editing state of an item open in the middle (see edFor)
  heads: new Map(),   // subset id -> its headline as typed and not in the file yet (see queueHeadline)
  subsetJobs: new Map(),   // subset id -> one-click changes waiting to be saved (see mutateSubset)
  ed: null,         // the one being edited
  lastDoc: null,    // {kind, id}: where the document was, for "Back to the resume" from a page
  docOpen: new Set(),   // entries not in the subset, opened as cards anyway
  // the fact layer starts unfolded (user, 2026-11-15); this holds the ones folded by hand
  factClosed: new Set(),
  here: null,       // the card at the top of the document (marked in the outline)
  saving: 0, refreshAfterSave: false,
  editLang: null,
  render: { timer: null, busy: false, again: false, last: null },
  zoom: "fit",
  layoutOpen: false,
  ai: {},        // entryId -> {chat, action, snapshot, done}: what Claude was asked to change, for the diff + undo
  lines: {},     // lang -> {entryId: {bulletIndex: {n, fill}}}: measured by the last render in that language
  meta: {},      // lang -> {entryId: {kind: {n, fill}}}: the lines under each title (resume/render/latex.py _meta_lines)
  linesFor: {},  // lang -> subset id the measurement belongs to
  missing: [],   // entries lacking text in the previewed language (from the last render)
  evidence: {},  // entryId -> {state, paths: [...]}: have the project folders changed since Claude read them
  chat: { list: [], id: null, meta: null, messages: [], running: false, live: null, liveEl: null, available: false,
          queue: [], files: [], waiting: new Set(), thinking: 0 },
  claude: { info: null, limits: {}, modes: [] },   // what the user's Claude Code offers (GET /api/claude)
  w: {},         // custom controls created once: subset, chat, tpl
};

const doc = () => S && S.doc;   // null until the first state arrives
const langs = () => (doc().settings && doc().settings.languages) || ["en"];
const sections = () => doc().sections || [];
const entries = () => doc().entries || [];
const subsets = () => (doc() && doc().subsets) || [];   // none yet while the file loads (Applying can draw first)
const subset = () => subsets().find((v) => v.id === ui.subsetId) || null;
const ALL = "ALL";
const isAll = () => ui.subsetId === ALL;
const subsetName = (v) => (v && v.id === ALL ? t("All entries") : (v && (v.label || v.id)) || "");
const entryById = (id) => entries().find((e) => e.id === id) || null;
// what people see: the entry's number inside its own section (library order); ids stay internal
function localNo(e) { return entries().filter((x) => x.section === e.section).findIndex((x) => x.id === e.id) + 1; }
function entryLabel(e) {
  if (!e) return "";
  const sec = sectionById(e.section);
  return `${(sec && display(sec.title)) || e.section || t("Unsorted")} #${localNo(e)}`;
}
const sectionById = (id) => sections().find((s) => s.id === id) || null;
// a copy of `list` with the item at `from` taken out and put back at `to`
const moved = (list, from, to) => { const o = [...list]; o.splice(to, 0, ...o.splice(from, 1)); return o; };
// every section id in this subset's order (same rule as model.section_order: unlisted ones go last)
function sectionOrder(v) {
  const all = sections().map((s) => s.id);
  return [...new Set([...((v && v.sections) || []).filter((id) => all.includes(id)), ...all])];
}

function itemHash(kind, id) {
  if (!S) return null;
  if (kind === "entry" || kind === "subset") return (S.hashes[kind] || {})[id] || null;
  return S.hashes[kind] || null;
}
function currentItem(kind, id) {
  if (kind === "entry") return entryById(id);
  if (kind === "subset") return subsets().find((v) => v.id === id) || null;
  return doc()[kind];
}

// Any text value is a plain string (all languages) or a map {en: "...", de: "..."}.
function getT(v, lang) { return v && typeof v === "object" ? v[lang] ?? "" : v ?? ""; }
function isNeutral(v) { return !(v && typeof v === "object"); }
function setT(old, lang, val) {
  const ls = langs();
  if (ls.length <= 1 && isNeutral(old)) return val;
  const obj = old && typeof old === "object" ? { ...old } : old ? Object.fromEntries(ls.map((l) => [l, old])) : {};
  obj[lang] = val;
  return obj;
}
function display(v) {
  const L = (subset() && subset().lang) || langs()[0];
  return getT(v, L) || (v && typeof v === "object" ? Object.values(v).find(Boolean) : "") || "";
}
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function shortDate(v) {
  const s = display(v).trim();
  if (!s) return "";
  if (/^(present|now|current|至今)$/i.test(s)) return t("now");
  const m = s.match(/^(\d{4})-(\d{1,2})/);
  return m ? `${m[1]}.${String(m[2]).padStart(2, "0")}` : s;
}
const isPresent = (v) => /^(present|now|current|至今)$/i.test(String(v ?? "").trim());
function entryMeta(e) {
  const a = shortDate(e.start);
  let b = shortDate(e.end);
  if (b && e.expected && !isPresent(e.end)) b = t("{date} (expected)", { date: b });
  if (a && b && isPresent(e.end)) return t("{start} – now", { start: a });   // Chinese: "2026.09至今", no dash
  return a && b ? `${a} – ${b}` : a || b || "";
}

// ================================================================ data sync
// One request at a time, asked again when something changed meanwhile: two in flight could answer in the wrong
// order, and the older one then stayed on screen until the next change (CI, 2026-12-22).
function refresh() {
  if (ui.saving) { ui.refreshAfterSave = true; return Promise.resolve(); }
  if (ui.refreshing) { ui.refreshAgain = true; return ui.refreshing; }
  ui.refreshing = (async () => {
    do {
      ui.refreshAgain = false;
      const n = ui.stateN;
      const s = await api("GET", "/api/state");
      // a save answered while this was on its way: this one may be from before it
      if (ui.stateN !== n && S && s.digest !== S.digest) { ui.refreshAgain = true; continue; }
      applyState(s);
      syncEditor();
      scheduleRender();
      if (W.ws === "interview") paintInterview();   // an entry's questions, changed by the AI or the resume editor
    } while (ui.refreshAgain);
  })().finally(() => { ui.refreshing = null; });
  return ui.refreshing;
}

function applyState(s) {
  markGone(s);
  S = s;
  ui.stateN = (ui.stateN || 0) + 1;
  if (!subsets().some((v) => v.id === ui.subsetId)) {
    const saved = store("subset") || store("version");   // "version": remembered before subsets were named
    ui.subsetId = subsets().some((v) => v.id === saved) ? saved : ALL;
  }
  if (!ui.editLang || !langs().includes(ui.editLang)) {
    ui.editLang = (subset() && langs().includes(subset().lang) && subset().lang) || langs()[0];
  }
  ui.chat.available = !!(s.claude && s.claude.available);
  // evidence paths changed (picked here, typed, or edited by Claude): look at the folders again
  const evSig = JSON.stringify(entries().map((e) => [e.id, e.evidence || []]));
  if (ui.evSig !== undefined && evSig !== ui.evSig) checkEvidence(true);
  ui.evSig = evSig;
  renderTopbar();
  renderLibrary();
  renderPreviewToolbar();
  renderComposerState();
  paintSkills(false);   // the catalog's levels or the subset's picks changed: the chips say so
  // the versions page is open and the subset's text changed (here, by Claude, by hand): where it stands may have too
  if (ui.sel.kind === "versions" && VS.for === ui.sel.id && VS.list && !VS.loading && VS.digest !== s.digest &&
      JSON.stringify(versionStatus(ui.sel.id)) !== JSON.stringify(VS.list.status)) {
    for (const k of Object.keys(VS.compare)) if (k.endsWith(">now")) delete VS.compare[k];
    loadVersions(ui.sel.id, { quiet: true });
  }
}

// an entry or subset deleted elsewhere while it holds unsaved typing: the text stays here, with the place it had, until
// the user puts it back or lets it go (goneBanner)
function markGone(s) {
  for (const ed of ui.eds.values()) {
    if (!["entry", "subset"].includes(ed.kind) || !S) continue;
    const list = (state) => (state.doc || {})[ed.kind === "entry" ? "entries" : "subsets"] || [];
    if (list(s).some((x) => x.id === ed.id)) { ed.gone = null; continue; }
    const at = list(S).findIndex((x) => x.id === ed.id);
    if (at < 0 || !ed.dirty || ed.gone) continue;
    clearTimeout(ed.timer);
    ed.conflict = null;
    ed.gone = { at, refs: ed.kind === "entry" ? Object.fromEntries(subsets().filter((v) => (v.entries || []).includes(ed.id)).map((v) => [v.id, v.entries.indexOf(ed.id)])) : {} };
    setSaveStatus(t("Conflict"), true);
  }
}

// ---- editing ------------------------------------------------------------------
// Every item open in the middle keeps its own draft, base hash and save timer: the document shows
// Profile and every entry at once (docs/LAYOUT.md), so leaving a card with unsaved typing still saves
// it, and a change from elsewhere refreshes that card alone. `ui.ed` is the one being edited (the card
// last clicked into, or the page open); ui.draft / ui.formBase / ui.dirty / ui.conflict are its fields.
function edFor(kind, id = null) {
  const key = `${kind}:${id ?? ""}`;
  let ed = ui.eds.get(key);
  if (!ed) {
    ed = { kind, id, key, draft: clone(currentItem(kind, id)), base: itemHash(kind, id), dirty: false, seq: 0, saving: null, timer: null, conflict: null,
      failed: "", tries: 0, gone: null, renames: null };
    ui.eds.set(key, ed);
  }
  return ed;
}
// what the file says now, for an item without unsaved edits
function resetEd(ed) {
  ed.draft = into(ed.draft, clone(currentItem(ed.kind, ed.id)));
  ed.base = itemHash(ed.kind, ed.id);
  ed.dirty = false;
  ed.conflict = null;
  ed.failed = "";
  ed.renames = null;
}
// `to` says what `from` says and stays the same object, inside too: a panel opened before (a month, a path being
// typed) still writes into the draft that is saved
function into(to, from) {
  if (!to || !from || typeof to !== "object" || typeof from !== "object" || Array.isArray(to) !== Array.isArray(from)) return from;
  if (Array.isArray(to)) {
    to.length = Math.min(to.length, from.length);
    from.forEach((x, i) => { to[i] = into(to[i], x); });
    return to;
  }
  for (const k of Object.keys(to)) if (!(k in from)) delete to[k];
  for (const [k, x] of Object.entries(from)) to[k] = into(to[k], x);
  return to;
}
const edOf = (draft) => [...ui.eds.values()].find((ed) => ed.draft === draft) || null;
const stale = (ed) => !ed.dirty && !ed.conflict && !ed.saving && ed.base !== itemHash(ed.kind, ed.id);
for (const [name, field] of [["draft", "draft"], ["formBase", "base"], ["dirty", "dirty"], ["conflict", "conflict"]]) {
  Object.defineProperty(ui, name, { get: () => (ui.ed ? ui.ed[field] : field === "dirty" ? false : null), set: (v) => { if (ui.ed) ui.ed[field] = v; } });
}

// state changed elsewhere (Claude, another window): refresh what is stale, or flag a conflict
function syncEditor() {
  const { kind, id } = ui.sel;
  if (kind === "posting" || kind === "versions") return;   // not in resume.yaml / kept current by applyState
  if (docMode()) { syncDocument(); return; }
  if (kind === "subset" && !currentItem(kind, id)) { if (!(ui.eds.get("subset:" + id) || {}).gone) ui.eds.delete("subset:" + id); select("profile"); return; }
  const ed = ui.ed;
  if (!ed || itemHash(ed.kind, ed.id) === ed.base) return;
  if (ed.dirty) { ed.conflict = { current: clone(currentItem(kind, id)) }; paintEditor(); return; }
  resetEd(ed);
  paintEditor({ flash: true });
}

function touch(ed = ui.ed) {
  if (!ed) return;
  ed.dirty = true;
  ed.seq++;
  setSaveStatus(t("Unsaved"));
  clearTimeout(ed.timer);
  ed.timer = setTimeout(() => saveItem(ed), 550);
}

function setSaveStatus(msg, bad = false) {
  const el = $("#save-status");
  if (el.textContent !== msg) el.textContent = msg;   // every keystroke says "Unsaved": only a change costs a layout
  el.classList.toggle("bad", bad);
}

// what the corner says: a save that failed, a conflict or text not in the file yet is said until it is dealt with, also
// when something else was saved meanwhile
function savedStatus() {
  const eds = [...ui.eds.values()], heads = [...ui.heads.values()];
  if (eds.some((ed) => ed.conflict || ed.gone)) { setSaveStatus(t("Conflict"), true); return; }
  const failed = [...eds, ...heads].find((x) => x.failed);
  if (failed) setSaveStatus(t("Save failed: {error}", { error: failed.failed }), true);
  else if (ui.saving) setSaveStatus(t("Saving…"));
  else setSaveStatus(heads.length || eds.some((ed) => ed.dirty) ? t("Unsaved") : t("Saved"));
}

// save what is unsaved: everything (before an action that needs the file current), or with `force` the open item over
// a conflict ("Keep mine"). true once all of it is in the file.
async function saveDraft(force = false) {
  if (force) return saveItem(ui.ed, true);
  const a = document.activeElement;
  if (a && a.commitValue) a.commitValue();   // an ID being typed counts as entered
  return saveAll();
}
// starts every request at once, before anything is waited for: the page may be closing
async function saveAll() {
  const done = await Promise.all([...[...ui.eds.values()].filter((ed) => ed.dirty || ed.saving).map((ed) => saveItem(ed)),
    ...[...ui.heads.values()].map(saveHeadline), flushLayout()]);
  return done.every(Boolean);
}

// true once the item is in the file, false while it isn't (refused, no connection, a conflict)
function saveItem(ed, force = false) {
  if (!ed) return Promise.resolve(true);
  clearTimeout(ed.timer);
  if (ed.saving) return ed.saving.then(() => saveItem(ed, force));   // what was typed since it left goes next
  if (!ed.dirty || ed.gone || (ed.conflict && !force)) return Promise.resolve(!ed.dirty);
  ed.saving = putItem(ed, force);
  return ed.saving;
}

// a save that failed for a reason that passes (no connection, a busy disk) is tried again, after 2, 4, 8… up to 60 s
const retryAfter = (tries) => Math.min(60000, 2000 * 2 ** (tries - 1));
const passes = (e) => !e.status || e.status >= 500;

async function putItem(ed, force) {
  const seq = ed.seq;
  const sent = clone(ed.draft);   // typing goes on while it is on its way
  const renames = ed.renames && { ...ed.renames };
  ui.saving++;
  setSaveStatus(t("Saving…"));
  try {
    const s = await api("PUT", "/api/item", { kind: ed.kind, id: ed.id, data: sent, base: force ? null : ed.base, ...(renames ? { renames } : {}) });
    if ((ed.kind === "entry" || ed.kind === "subset") && sent.id !== ed.id) moveEd(ed, sent.id);   // renamed (a subset's id)
    if (renames) {   // what was renamed again meanwhile, from the ids the file has now
      const left = Object.entries(ed.renames).map(([old, now]) => [renames[old] ?? old, now]).filter(([a, b]) => a !== b);
      ed.renames = left.length ? Object.fromEntries(left) : null;
    }
    ed.failed = "";
    ed.tries = 0;
    if (ed.seq === seq) ed.dirty = false;
    applyState(s);
    ed.base = itemHash(ed.kind, ed.id);
    if (!ed.dirty) ed.draft = into(ed.draft, clone(currentItem(ed.kind, ed.id)));   // what the service added (a contact's id)
    if (ed.conflict) { ed.conflict = null; paintItem(ed); }
    if (ed.dirty) ed.timer = setTimeout(() => saveItem(ed), 300);
    scheduleRender(100);   // the save already waited for a pause in typing
    return !ed.dirty;
  } catch (e) {
    if (e.status === 409) {
      ed.conflict = { current: e.data && e.data.current };
      paintItem(ed);
    } else if (e.status === 410) ui.refreshAfterSave = true;   // deleted elsewhere: the state fetched next says so (markGone)
    else if (e.status === 400 && ed.kind === "subset" && sent.id !== ed.id && ed.draft.id === sent.id) {
      ed.draft.id = ed.id;   // the ID was refused, not the rest: that is saved without it
      toast(e.message, { warn: true, ms: 6000 });
      if (ui.ed === ed) paintItem(ed);
      ed.timer = setTimeout(() => saveItem(ed), 0);
    } else {
      ed.failed = e.message;
      if (passes(e)) ed.timer = setTimeout(() => saveItem(ed), retryAfter(++ed.tries));
    }
    return false;
  } finally {
    ed.saving = null;
    ui.saving--;
    savedStatus();
    if (!ui.saving && ui.refreshAfterSave) { ui.refreshAfterSave = false; refresh(); }
  }
}

// an item under its new id: its draft, and for a subset the headline and the changes still waiting for it
function moveEd(ed, id) {
  const old = ed.id;
  ui.eds.delete(ed.key);
  ed.id = id;
  ed.key = `${ed.kind}:${id}`;
  ui.eds.set(ed.key, ed);
  if (ui.ed === ed) {
    ui.sel.id = id;
    const shown = $("#active .ed-head .id");
    if (shown && ed.kind === "subset") shown.textContent = id;
  }
  if (ed.kind !== "subset") return;
  if (ui.subsetId === old) { ui.subsetId = id; store("subset", id); }
  for (const map of [ui.heads, ui.subsetJobs]) {
    const x = map.get(old);
    if (x) { map.delete(old); x.id = id; map.set(id, x); }
  }
}

// an ID is taken as a whole (Enter, or leaving the box), never half typed. `take(value)` uses it, or says why it can't
// be used; the box then goes back to the one in use.
function wholeValue(input, current, take) {
  input.commitValue = () => {
    const val = input.value.trim();
    const why = val === current() ? "" : !val ? t("An ID is required") : take(val);
    if (why) toast(why, { warn: true, ms: 6000 });
    input.value = current();
    savedStatus();
  };
  input.addEventListener("input", () => setSaveStatus(t("Unsaved")));
  input.addEventListener("change", input.commitValue);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) input.commitValue(); });
  return input;
}

// Changes to a subset made in one step (ticks, order, template, layout, the headline): made on what the file says now,
// one save at a time per subset; those that come while one is on its way go together in the next. true once saved.
function mutateSubset(fn, { id = ui.subsetId, quiet = false } = {}) {
  let job = ui.subsetJobs.get(id);
  const fresh = !job;
  if (fresh) ui.subsetJobs.set(id, job = { id, waiting: [] });
  const saved = new Promise((done) => job.waiting.push({ fn, quiet, done }));
  if (fresh) runSubsetJob(job);
  return saved;
}
async function runSubsetJob(job) {
  while (job.waiting.length) {
    const batch = job.waiting.splice(0);
    let ok = false;
    try { ok = await putSubset(job, batch); }
    catch (e) {
      ui.subsetError = e.message;
      if (batch.some((x) => !x.quiet)) toast(t("Save failed: {error}", { error: e.message }));
    }
    for (const x of batch) x.done(ok);
  }
  ui.subsetJobs.delete(job.id);
}
async function putSubset(job, batch) {
  const own = ui.eds.get("subset:" + job.id);
  if (own && (own.dirty || own.saving)) await saveItem(own);   // Subset settings' own typing first, or the two would conflict
  for (let attempt = 0; ; attempt++) {
    // ALL may not be in the file yet; the server adds it on first save
    const v = clone(subsets().find((x) => x.id === job.id) || (job.id === ALL ? { id: ALL, label: "All entries", lang: langs()[0], template: "classic", headline: "", layout: {} } : null));
    if (!v) return false;
    for (const x of batch) x.fn(v);
    try {
      applyState(await api("PUT", "/api/item", { kind: "subset", id: job.id, data: v, base: itemHash("subset", job.id) }));
      syncEditor();
      scheduleRender(200);
      return true;
    } catch (e) {
      if (e.status !== 409 || attempt >= 4) throw e;
      applyState(await api("GET", "/api/state"));
    }
  }
}

// ================================================================ top bar
const TEMPLATE_NAMES = (id) => ((S.templates || []).find((t) => t.id === id) || {}).name || id;

function renderTopbar() {
  const jobs = subsets().filter((v) => v.id !== ALL);
  const all = `ALL · ${t("All entries")}`;
  const opts = [{ value: ALL, label: all, short: all, desc: t("The whole library, not limited to one page") }];
  for (const v of jobs) opts.push({ value: v.id, label: v.label || v.id, group: t("Subsets"), hint: `${langShort(v.lang)} · ${TEMPLATE_NAMES(v.template)}` });
  if (!jobs.length) opts.push({ value: "__none", label: t("No subsets yet"), desc: t("Click ··· on the right to create one"), group: t("Subsets"), disabled: true });
  ui.w.subset.setOptions(opts, ui.subsetId);
  renderVersionChip();
}

function openSubsetMenu() {
  const v = subset();
  const job = v && v.id !== ALL;
  const bilingual = langs().length > 1;
  const inV = job ? (v.entries || []).map(entryById).filter(Boolean) : entries();
  const lacking = (l) => inV.filter((e) => missingIn(e, l)).length;
  const long = longBullets().length;
  openMenu($("#subset-menu-btn"), [
    job && { label: t("Subset settings"), hint: t("Name, ID, headline"), icon: "settings", onClick: () => select("subset", ui.subsetId) },
    { label: t("New subset"), hint: t("Blank, tick entries yourself"), icon: "plus", onClick: () => newSubset(null) },
    v && { label: job ? t("Duplicate this subset") : t("New subset (with every entry ticked)"), icon: "copy", onClick: () => newSubset(ui.subsetId) },
    job && "sep",
    job && { label: t("Version history"), icon: "history", onClick: () => select("versions", ui.subsetId) },
    "sep",
    { header: job ? t("Ask AI about this subset") : t("Ask AI about all entries") },
    ...(bilingual ? langs().map((l) => ({ label: t("Fill in the {lang} version", { lang: langName(l) }),
      hint: lacking(l) ? t("{n} entry lacks it", { n: lacking(l) }, "{n} entries lack it") : t("All done"), icon: "translate", disabled: !ui.chat.available || !lacking(l),
      onClick: () => aiBatch("batch_translate", { target: l }) })) : []),
    { label: t("Adjust bullet length"), hint: long ? t("{n} bullet", { n: long }, "{n} bullets") : t("All within the range"), icon: "compress", disabled: !ui.chat.available || !long,
      onClick: () => aiBatch("batch_fit") },
    "sep",
    { label: t("Open the export folder"), icon: "folder", onClick: revealExports },
    job && "sep",
    job && { label: t("Delete this subset"), icon: "trash", danger: true, onClick: deleteSubset },
  ], { align: "start", focusFirst: false });
}

async function switchSubset(id) {
  await saveDraft();
  ui.subsetId = id;
  store("subset", id);
  VS.viewing = null;
  paintViewing();
  const v = subset();
  if (v && langs().includes(v.lang)) ui.editLang = v.lang;
  ui.missing = [];
  renderTopbar();
  renderLibrary();
  renderPreviewToolbar();
  renderComposerState();
  if (ui.sel.kind === "subset" || ui.sel.kind === "versions") select(id === ALL ? "profile" : ui.sel.kind, id === ALL ? null : id);   // ALL has neither
  else paintEditor({ keepScroll: true });   // the document in this subset's order
  clearPages();
  scheduleRender(0);
}

async function newSubset(copyFrom) {
  const fromAll = copyFrom === ALL;
  const label = await modal({
    title: copyFrom && !fromAll ? t("Duplicate subset") : t("New subset"),
    message: fromAll ? t("Every entry starts ticked; untick the ones this subset doesn't need.") : copyFrom ? t("Copies this subset's entries, headline and layout.") : t("Starts blank; tick the entries for this subset in the library on the left."),
    input: copyFrom && !fromAll ? t("{name} (copy)", { name: subsetName(subset()) }) : "", placeholder: t("Subset name, e.g. AI Agent Engineer"), ok: t("Create"),
  });
  if (!label || !label.trim()) return;
  try {
    const r = await api("POST", "/api/subsets", { label: label.trim(), copy_from: copyFrom });
    applyState(r);
    switchSubset(r.id);
    toast(fromAll || copyFrom ? t("Created the subset “{name}”", { name: label.trim() }) : t("Created the subset “{name}”; tick its entries on the left", { name: label.trim() }));
  } catch (e) { toast(e.message); }
}

async function deleteSubset() {
  if (!(await modal({ title: t("Delete the subset “{name}”?", { name: subsetName(subset()) }), message: t("Only this subset's setup goes (which entries, headline, template and layout); the library itself is untouched."), ok: t("Delete"), danger: true }))) return;
  await saveDraft();
  const id = ui.subsetId, was = clone(subset()), at = subsets().findIndex((v) => v.id === id);
  let s;
  try { s = await api("DELETE", "/api/subsets/" + encodeURIComponent(id)); }
  catch (e) { toast(t("Could not be deleted: {error}", { error: e.message }), { warn: true }); return; }
  const ed = ui.eds.get("subset:" + id);
  if (ed) { clearTimeout(ed.timer); ui.eds.delete(ed.key); }
  ui.heads.delete(id);
  VS.viewing = null;
  paintViewing();
  ui.subsetId = null;
  applyState(s);
  await select("profile");
  clearPages();
  scheduleRender(0);
  if (!was) return;
  toast(t("Deleted the subset “{name}”", { name: was.label || id }), { ms: 10000, action: { label: t("Undo"), fn: async () => {
    try { applyState(await api("POST", "/api/put-back", { kind: "subset", data: was, at })); }
    catch (e) { toast(e.message, { warn: true }); return; }
    switchSubset(id);
  } } });
}

async function revealExports() {
  const r = await api("POST", "/api/reveal", { exports: true }).catch(() => ({}));
  if (!r.ok) toast(t("Nothing exported yet; export once and this folder opens"));
}

// ================================================================ left: the chat (every workspace)
// the chat pane, shown if it was hidden, with the composer focused
function showChat() {
  if (!chatShown()) setChatPane(true);
  else renderChat();
  setTimeout(() => $("#chat-input").focus(), 0);
}

// ================================================================ middle: the outline rail (the library)
function renderLibrary() {
  keepPlace(document.body, drawLibrary, ".entry, .nav-row");
}
// A part of the page drawn anew leaves the keyboard on nothing (a second arrow press did nothing): it goes back to the
// same control of the same row. Rows are known by data-key or data-row; a control the row no longer has gives way to
// the first one it has.
function keepPlace(root, draw, rows = ".doc-card, .doc-fold, .sort-row, .lr, .sec-row") {
  const a = document.activeElement;
  const row = a && a !== document.body && root.contains(a) ? a.closest(rows) : null;
  const keyOf = (x) => x.dataset.key || x.dataset.row;
  // a click leaves no visible focus on a button, so there is none to keep
  if (!row || !keyOf(row) || !(a.matches("input, textarea") || a.matches(":focus-visible"))) { draw(); return; }
  const key = keyOf(row), text = a.matches("input, textarea");
  const like = (x) => x.tagName === a.tagName && x.className.replace(/ ?\bon\b/, "") === a.className.replace(/ ?\bon\b/, "") && x.dataset.key === a.dataset.key;
  const all = (r) => [...r.querySelectorAll("button, input, textarea, [tabindex]")];
  const nth = all(row).filter(like).indexOf(a);
  const sel = text ? [a.selectionStart, a.selectionEnd] : null;
  const pop = !!a.closest(".outline-pop");
  draw();
  if (a.isConnected || document.activeElement && document.activeElement !== document.body) return;
  const again = [...root.querySelectorAll(rows)].find((x) => keyOf(x) === key && !!x.closest(".outline-pop") === pop);
  if (!again) return;
  const same = all(again).filter(like);
  const to = [same[nth], ...(text ? [] : [...same, ...all(again)])].find((x) => x && !x.disabled);
  if (!to) return;
  to.focus({ preventScroll: true });
  if (sel && sel[0] != null) try { to.setSelectionRange(...sel); } catch (_) { /* no caret */ }
}
function drawLibrary() {
  ScrollProbe.renders++;   // counted against a scroll being measured (ui.js): a redraw mid-gesture is a dropped frame
  const lib = $("#library");
  const scroll = lib.scrollTop;
  lib.replaceChildren(h("div", { class: "rail-head" },
    h("span", { class: "t" }, t("Outline")),
    h("button", { class: "btn icon sm ghost", title: t("Collapse the outline into a strip above the resume (it opens on hover)"), "aria-label": t("Collapse the outline"),
      onclick: () => setOutline(false) }, icon("chevLeft"))), ...outlineRows());
  lib.scrollTop = scroll;
  const pop = Float.cur && Float.cur.panel.classList.contains("outline-pop") ? Float.cur.panel : null;
  if (pop) {
    const s = pop.scrollTop;
    pop.replaceChildren(...outlineRows({ pop: true }));
    pop.scrollTop = s;
  }
  paintHere();
}

// the outline's rows, in the rail or in the strip's panel: the pages, then every section with its entries
// (ticks and order for the subset, counts, "+", the new-progress and missing-language marks)
function outlineRows({ pop = false } = {}) {
  const out = [];
  const v = subset();
  const nav = (kind, label, ic, id = null) => h("button", { class: "nav-row" + (ui.sel.kind === kind ? " on" : ""), "data-key": kind === "profile" ? "profile:" : null,
    onclick: () => { if (pop && !["profile", "entry"].includes(kind)) closeFloat(); select(kind, id); } }, icon(ic), label);
  const job = v && v.id !== ALL;
  if (pop) out.push(h("div", { class: "rail-head" }, h("span", { class: "t" }, t("Outline")),
    h("button", { class: "btn sm ghost", title: t("Keep the outline as a rail beside the resume"), onclick: () => setOutline(true) }, icon("chevRight"), t("Pin"))));
  const info = nav("details", t("Applicant information"), "clipboard");
  out.push(nav("profile", t("Profile"), "user"), info, nav("materials", t("Supporting documents"), "clip"),
    nav("sections", t("Sections & resume settings"), "grid"));
  if (job) {
    const st = versionStatus(v.id) || {};
    const row = nav("versions", t("Versions"), "history", v.id);
    row.append(h("span", { class: "nav-count" },
      !st.last_sent ? "" : st.sent_same ? `v${vName(v.id, st.sent_same)}` : t("v{n} · not sent yet", { n: st.next })));
    out.push(nav("subset", t("Subset settings"), "settings", v.id), row);
  }
  out.push(h("div", { class: "lib-hint" + (job ? " job" : "") }, job
    ? [h("b", null, subsetName(v)), ": " + t("tick = in this subset's resume")]
    : [h("b", null, "ALL"), ": " + t("every entry lives here. Create a subset, then tick the ones it needs")]));
  const changed = entries().filter((e) => (ui.evidence[e.id] || {}).state === "changed");
  if (changed.length) {
    out.push(h("div", { class: "lib-update" },
      icon("refresh"),
      h("span", { class: "nb-text" }, changed.length === 1
        ? t("“{name}” has new progress", { name: display(changed[0].title) || entryLabel(changed[0]) })
        : t("{n} project has new progress since the last sync", { n: changed.length }, "{n} projects have new progress since the last sync")),
      changed.length === 1
        ? h("button", { class: "btn sm", onclick: () => select("entry", changed[0].id) }, t("View"))
        : h("button", { class: "btn sm", "data-ai": "batch", title: ui.chat.available ? null : missingAgentText(), disabled: !ui.chat.available, onclick: () => aiBatch("batch_sync") }, icon("sparkle"), t("Update one by one"))));
  }

  const included = new Set(job ? v.entries || [] : entries().map((e) => e.id));
  const order = job ? v.entries || [] : entries().map((e) => e.id);
  for (const sec of sectionOrder(v).map(sectionById).filter(Boolean)) {   // same order as this subset's resume
    const mine = entries().filter((e) => e.section === sec.id);
    const inV = order.map(entryById).filter((e) => e && e.section === sec.id);
    const outV = mine.filter((e) => !included.has(e.id));
    out.push(h("div", { class: "lib-section" },
      h("div", { class: "lib-head" },
        h("span", null, h("span", { class: "t" }, display(sec.title) || sec.id), mine.length ? h("span", { class: "n" }, job ? `${inV.length}/${mine.length}` : mine.length) : null),
        h("button", { class: "btn icon sm ghost", title: t("Add an entry to “{section}”", { section: display(sec.title) || sec.id }), onclick: () => { if (pop) closeFloat(); newEntry(sec.id); } }, icon("plus"))),
      [...inV, ...outV].map((e, i) => entryRow(e, included.has(e.id), i, inV.length, job))));
  }
  const orphans = entries().filter((e) => !sectionById(e.section));
  if (orphans.length) out.push(h("div", { class: "lib-section" }, h("div", { class: "lib-head" }, h("span", { class: "t" }, t("Unsorted"))), orphans.map((e) => entryRow(e, included.has(e.id), 0, 0, job))));
  if (!entries().length) out.push(h("div", { class: "empty" }, h("div", null, t("The library is empty"))));
  if (S.warnings && S.warnings.length) out.push(h("div", { class: "warnings" }, S.warnings.map((w) => h("div", null, w))));
  return out;
}

function entryRow(e, isIn, idx, nIn, hasSubset) {
  const active = ui.sel.kind === "entry" && ui.sel.id === e.id;
  const meta = entryMeta(e);
  const ev = (ui.evidence[e.id] || {}).state;
  const gaps = langs().length > 1 ? langs().filter((l) => missingIn(e, l)) : [];
  return h("div", { class: "entry" + (isIn ? "" : " out") + (active ? " on" : ""), "data-id": e.id, "data-key": "entry:" + e.id, onclick: () => select("entry", e.id) },
    hasSubset && h("button", {
      class: "check" + (isIn ? " on" : ""), role: "checkbox", "aria-checked": String(isIn),
      title: isIn ? t("Remove from this subset") : t("Add to this subset"),
      onclick: (ev) => { ev.stopPropagation(); toggleInclude(e.id, !isIn); },
    }),
    h("span", { class: "e-no" }, localNo(e)),
    h("span", { class: "e-main" },
      // the dot sits beside the title, not in it: a long title ends in an ellipsis and the dot stays in sight
      h("span", { class: "e-head" }, h("span", { class: "e-title" }, display(e.title) || t("(untitled)")),
        ev === "changed" && h("span", { class: "e-dot", title: t("The project folder changed since the last sync") }),
        ev === "missing" && h("span", { class: "e-dot bad", title: t("The evidence folder can't be found") })),
      (meta || gaps.length > 0) && h("span", { class: "e-meta" }, meta && h("span", { class: "e-when" }, meta),
        gaps.map((l) => h("span", { class: "e-gap", title: t("Some text has no {lang} yet; the {lang} resume shows another language there for now", { lang: langName(l) }) }, t("No {lang}", { lang: langShort(l) }))))),
    isIn && h("span", { class: "e-tools" },
      h("button", { class: "btn icon sm ghost", title: t("Move up"), disabled: idx === 0, onclick: (ev) => { ev.stopPropagation(); hasSubset ? moveInSubset(e.id, -1) : moveInLibrary(e.id, -1); } }, icon("up")),
      h("button", { class: "btn icon sm ghost", title: t("Move down"), disabled: idx >= nIn - 1, onclick: (ev) => { ev.stopPropagation(); hasSubset ? moveInSubset(e.id, 1) : moveInLibrary(e.id, 1); } }, icon("down"))));
}

function toggleInclude(id, on) {
  mutateSubset((v) => {
    v.entries = (v.entries || []).filter((x) => x !== id);
    if (on) v.entries.push(id);
  });
}

function moveInSubset(id, dir) {
  mutateSubset((v) => {
    const list = v.entries || [];
    const sec = (entryById(id) || {}).section;
    const same = list.map((x, i) => [x, i]).filter(([x]) => (entryById(x) || {}).section === sec);
    const k = same.findIndex(([x]) => x === id);
    const other = same[k + dir];
    if (!other) return;
    const i = same[k][1], j = other[1];
    [list[i], list[j]] = [list[j], list[i]];
  });
}

// in ALL, the arrows reorder the library itself
async function moveInLibrary(id, dir) {
  try { applyState(await api("POST", `/api/entries/${encodeURIComponent(id)}/move`, { dir })); scheduleRender(200); }
  catch (e) { toast(t("Couldn't move it: {error}", { error: e.message })); }
}

async function newEntry(section) {
  await saveDraft();
  let r;
  try { r = await api("POST", "/api/entries", { section }); }
  catch (e) { toast(t("The entry could not be added: {error}", { error: e.message }), { warn: true }); return; }
  applyState(r);
  if (subset() && !isAll()) await mutateSubset((v) => { v.entries = [...(v.entries || []), r.id]; });
  await select("entry", r.id);
  const title = () => $("#active input[data-key=title]");
  if (title()) title().focus(); else setTimeout(() => title() && title().focus(), 30);
}

// ================================================================ middle: the document, or a page
// Profile and every entry are one document, each a card edited in place (docs/LAYOUT.md); the other
// kinds (sections, subset settings, versions, a posting) are pages that take its place until the user
// goes back to it. The rail on the left of the middle (renderLibrary) is its outline.
const docMode = (kind = ui.sel.kind) => kind === "profile" || kind === "entry";

async function select(kind, id = null) {
  const docShown = docMode() && !!$("#editor .doc-wrap");
  if (!docMode(kind)) await saveDraft();   // a page reads the file
  ui.sel = { kind, id };
  ui.ed = NOT_IN_FILE.has(kind) ? null : edFor(kind, id);
  if (ui.ed && stale(ui.ed)) resetEd(ui.ed);
  renderLibrary();
  renderComposerState();
  if (!docMode(kind)) { paintEditor({ keepScroll: false }); return; }
  ui.lastDoc = { kind, id };
  if (kind === "entry" && !ui.docOpen.has(id)) { ui.docOpen.add(id); if (docShown && !cardEl(ui.ed)) paintDocument(); }
  if (!docShown) paintDocument({ keepScroll: false });
  markActive();
  scrollToCard(ui.ed);
}

// "posting" is not part of resume.yaml: an evaluated job posting (jobs.js), opened from Job search or Applying
const BUILDERS = () => ({ entry: entryForm, profile: profileForm, sections: sectionsForm, subset: subsetForm, posting: postingView, versions: versionsView, details: detailsForm, materials: materialsPage });
const NOT_IN_FILE = new Set(["posting", "versions", "details", "materials"]);   // details: autofill/facts.py keeps it, beside the data file   // editor pages that aren't one item of resume.yaml

// the open item again as the file has it (its unsaved edits dropped), painted
function buildEditor(opts = {}) {
  if (ui.ed) resetEd(ui.ed);
  if (ui.ed && docMode()) paintItem(ui.ed, opts); else paintEditor(opts);
}
// the open item painted again from its draft (after a change that alters the form's shape)
function buildEditorKeepDraft() {
  if (ui.ed && docMode()) paintItem(ui.ed); else paintEditor({ keepScroll: true });
}

function paintEditor({ flash = false, keepScroll = true } = {}) {
  if (docMode()) { paintDocument({ keepScroll, flash }); return; }
  if (keepScroll) keepPlace($("#editor"), () => drawPage({ flash, keepScroll })); else drawPage({ flash, keepScroll });
}
function drawPage({ flash, keepScroll }) {
  const mid = $("#editor");
  const scroll = mid.scrollTop;
  const opened = keepScroll ? openFolds(mid) : null;   // the same page drawn anew: what the user opened stays open
  const wrap = h("div", { class: "editor is-page", id: "active" });   // not "page": that is a preview page
  // 简历 › this page, like the Applying pages' breadcrumbs
  const here = { details: "Applicant information", materials: "Supporting documents", sections: "Sections & resume settings", profile: "Profile", versions: "Versions", subset: "Subset settings" }[ui.sel.kind];
  wrap.append(crumbBar("page-back", [{ label: t("Resume"), go: () => select((ui.lastDoc || {}).kind || "profile", (ui.lastDoc || {}).id ?? null) }, here && t(here)],
    previewToggle()));
  if (ui.conflict) wrap.append(conflictBanner(ui.ed));
  if (ui.draft == null && ui.sel.kind !== "sections" && !NOT_IN_FILE.has(ui.sel.kind)) wrap.append(h("p", { class: "muted" }, t("Nothing here.")));
  else wrap.append(...[BUILDERS()[ui.sel.kind]()].flat(Infinity).filter(Boolean));
  mid.replaceChildren(wrap);
  reopenFolds(wrap, opened);   // before the scroll: an opened fold is part of the height scrolled to
  mid.scrollTop = keepScroll ? scroll : 0;
  if (flash) wrap.classList.add("flash");
}

function conflictBanner(ed) {
  return h("div", { class: "banner warn" }, icon("alert"),
    h("span", { class: "nb-text" }, t("The AI or another window just changed this item, and you have unsaved edits here.")),
    // either answer drops someone's text: each says whose, and the one that drops the user's own typing asks first
    h("span", { class: "banner-acts" }, h("button", { class: "btn sm", onclick: () => saveItem(ed, true) }, t("Keep mine")),
    h("button", { class: "btn sm danger-soft", onclick: async () => {
      if (!(await modal({ title: t("Discard your edits?"), message: t("What you typed here since the change goes, and the latest version loads."),
        ok: t("Discard mine, load the latest"), danger: true }))) return;
      resetEd(ed); savedStatus(); paintItem(ed, { flash: true });
    } }, t("Discard mine, load the latest"))));
}

// an entry or a subset deleted elsewhere with unsaved typing in it (markGone): said where its text was, and either answer
// is the user's
const goneEds = () => [...ui.eds.values()].filter((ed) => ed.gone && ed.dirty);
function goneBanner(ed) {
  const name = (ed.kind === "entry" ? display(ed.draft.title) : ed.draft.label) || t("(untitled)");
  const drop = () => { clearTimeout(ed.timer); ed.dirty = false; ed.failed = ""; ui.eds.delete(ed.key); savedStatus(); };
  return h("div", { class: "banner warn gone-item" }, icon("alert"),
    h("span", { class: "nb-text" }, t("The AI or another window deleted “{name}” while it had unsaved edits here.", { name })),
    h("span", { class: "banner-acts" }, h("button", { class: "btn sm", onclick: async () => {
      let s;
      try { s = await api("POST", "/api/put-back", { kind: ed.kind, data: { ...ed.draft, id: ed.id }, ...ed.gone }); }
      catch (e) { toast(e.message, { warn: true }); return; }
      drop();
      applyState(s);
      if (ed.kind === "subset") switchSubset(ed.id); else { paintDocument(); select("entry", ed.id); }
      scheduleRender();
    } }, t("Put it back with my edits")),
    h("button", { class: "btn sm danger-soft", onclick: async () => {
      if (!(await modal({ title: t("Discard your edits?"), message: t("“{name}” stays deleted, and what you typed in it goes.", { name }), ok: t("Discard my edits"), danger: true }))) return;
      drop(); paintDocument();
    } }, t("Discard my edits"))));
}

// ---- the document ----
// its order: Profile, then each section in the subset's order with its ticked entries in the subset's
// order; the entries not in the subset are folded to one line at the end of their section
function docLayout() {
  const v = subset();
  const job = !!(v && v.id !== ALL);
  const included = new Set(job ? v.entries || [] : entries().map((e) => e.id));
  const order = job ? v.entries || [] : entries().map((e) => e.id);
  const secs = sectionOrder(v).map(sectionById).filter(Boolean).map((sec) => ({
    sec, hidden: !!(v && (v.hide_sections || []).includes(sec.id)),
    inV: order.map(entryById).filter((e) => e && e.section === sec.id),
    outV: entries().filter((e) => e.section === sec.id && !included.has(e.id)),
  }));
  const orphans = entries().filter((e) => !sectionById(e.section));
  return { v, job, secs, orphans };
}
// what the document's shape depends on: repainted whole when it changes, card by card otherwise
function docSig() {
  const L = docLayout();
  return JSON.stringify([ui.subsetId, ui.editLang, langs(), L.secs.map((s) => [s.sec.id, display(s.sec.title), s.sec.kind, s.hidden, s.inV.map((e) => e.id),
    s.outV.map((e) => [e.id, ui.docOpen.has(e.id), display(e.title)])]), L.orphans.map((e) => e.id), goneEds().map((ed) => ed.key)]);
}

function paintDocument(opts = {}) {
  keepPlace($("#editor"), () => drawDocument(opts));
}
const MANY_ENTRIES = 40;
function drawDocument({ keepScroll = true, flash = false } = {}) {
  const mid = $("#editor");
  const anchor = keepScroll ? docAnchor() : null;
  const L = docLayout();
  // a long library: cards out of sight aren't laid out until they are scrolled to, and hold the height they had
  const many = entries().length > MANY_ENTRIES;
  const heights = new Map(many ? [...mid.querySelectorAll(".doc-card")].map((x) => [x.dataset.key, x.offsetHeight - 24]) : []);
  const wrap = h("div", { class: "editor doc-wrap" + (flash ? " flash" : "") + (many ? " many-cards" : "") },
    h("div", { class: "doc-top" }, outlineStrip(), h("span", { class: "spacer" }), langSwitch(), previewToggle()),
    goneEds().map(goneBanner),
    docCard(edFor("profile")));
  const group = (title, sid, list, outV, hidden = false) => {
    const n = list.length;
    wrap.append(h("div", { class: "doc-sec", "data-sec": sid || "" },
      h("h2", null, title), h("span", { class: "n" }, L.job && sid ? `${n}/${n + outV.length}` : n),
      hidden && h("span", { class: "chip", title: t("This section is hidden in “{name}”; Sections & resume settings shows it again", { name: subsetName(L.v) }) }, t("Hidden in this subset")),
      h("span", { class: "spacer" }),
      sid && h("button", { class: "btn icon sm ghost", title: t("Add an entry to “{section}”", { section: title }), onclick: () => newEntry(sid) }, icon("plus"))));
    if (sid && (sectionById(sid) || {}).kind === "list" && entries().some((e) => (e.tech || []).length)) wrap.append(skillStrip(sid));
    if (!list.length && !outV.length) wrap.append(h("p", { class: "doc-empty muted" }, t("No entries in this section yet.")));
    for (const e of list) wrap.append(docCard(edFor("entry", e.id)));
    for (const e of outV) wrap.append(ui.docOpen.has(e.id) ? docCard(edFor("entry", e.id), { out: true }) : foldedRow(e, L));
  };
  for (const s of L.secs) group(display(s.sec.title) || s.sec.id, s.sec.id, s.inV, s.outV, s.hidden);
  if (L.orphans.length) group(t("Unsorted"), null, L.orphans, []);
  if (!entries().length) wrap.append(h("div", { class: "empty doc-empty-lib" },
    h("div", { class: "t" }, t("The library is empty")),
    h("div", null, t("Put every real experience here; pick for each resume later.")),
    h("div", { class: "acts" },
      h("button", { class: "btn primary sm", onclick: () => newEntry((sections().find((s) => s.id === "projects") || sections()[0] || {}).id || "projects") }, icon("plus"), t("Add entry")),
      h("button", { class: "btn sm", onclick: () => startChatWith(t("Please import the experience from my old resume into resume.yaml. The old resume is at: "), { fresh: true, title: t("Import my old resume") }) }, icon("sparkle"), t("Let AI import")))));
  for (const x of heights.size ? wrap.querySelectorAll(".doc-card") : []) if (heights.get(x.dataset.key)) x.style.containIntrinsicBlockSize = `auto ${heights.get(x.dataset.key)}px`;
  mid.replaceChildren(wrap);
  ui.docSig = docSig();
  if (anchor) restoreAnchor(anchor); else mid.scrollTop = 0;
  markActive();
  spyNow();
}

function docCard(ed, { out = false } = {}) {
  if (stale(ed)) resetEd(ed);
  const body = ed.kind === "profile" ? profileForm(ed.draft) : entryForm(ed.draft, { out });
  const el = h("section", { class: "doc-card" + (out ? " out" : ""), "data-key": ed.key, "data-aid": "active",
    onfocusin: () => activate(ed), onpointerdown: () => activate(ed) },
  ed.conflict && conflictBanner(ed), body);
  // an edit always belongs to its own card, even when no focus event came first: taken before the field's handler
  for (const type of ["input", "change", "keydown"]) el.addEventListener(type, () => activate(ed), true);
  return el;
}

// an entry the subset doesn't have: one line, ticked into the subset or opened as a card
function foldedRow(e, L) {
  return h("div", { class: "doc-fold", "data-key": "entry:" + e.id },
    h("button", { class: "check", role: "checkbox", "aria-checked": "false", title: t("Add to this subset"), onclick: () => toggleInclude(e.id, true) }),
    h("button", { class: "df-title", title: t("Open it here"), onclick: () => select("entry", e.id) }, display(e.title) || t("(untitled)")),
    h("span", { class: "df-meta" }, entryMeta(e)),
    h("span", { class: "df-note" }, t("not in “{name}”", { name: subsetName(L.v) })));
}

// the card clicked into becomes the one being edited: the chat, the AI buttons and the rail follow it
function activate(ed) {
  if (ui.ed === ed) return;
  ui.ed = ed;
  ui.sel = { kind: ed.kind, id: ed.id };
  ui.lastDoc = { ...ui.sel };
  markActive();
  renderLibrary();
  renderComposerState();
}

const cardEl = (ed) => (ed ? $(`#editor .doc-card[data-key="${CSS.escape(ed.key)}"]`) : null);
// ids name the parts of the card being edited only (#active, #bullets, #evidence…), so code and tests
// that look for "the open item's bullets" find exactly one
function markActive() {
  const mid = $("#editor");
  for (const el of mid.querySelectorAll("[data-aid][id]")) el.removeAttribute("id");
  for (const el of mid.querySelectorAll(".doc-card.on")) el.classList.remove("on");
  const card = cardEl(ui.ed);
  if (!card) return;
  card.classList.add("on");
  card.id = "active";
  for (const el of card.querySelectorAll("[data-aid]")) el.id = el.dataset.aid;
}

function paintItem(ed, { flash = false } = {}) {
  const old = docMode() && cardEl(ed);
  if (old) {
    keepPlace($("#editor"), () => {
      const fresh = docCard(ed, { out: old.classList.contains("out") });
      old.replaceWith(fresh);
      if (flash) fresh.classList.add("flash");
      markActive();
    });
    return;
  }
  if (ed === ui.ed && !docMode()) paintEditor({ flash });
}

// state changed elsewhere, document open: the shape again if it changed, else the cards that are stale
function syncDocument() {
  for (const [key, ed] of ui.eds) if (ed.kind === "entry" && !entryById(ed.id) && !ed.dirty) ui.eds.delete(key);
  if (ui.sel.kind === "entry" && !entryById(ui.sel.id)) { ui.sel = { kind: "profile", id: null }; ui.ed = edFor("profile"); renderLibrary(); }
  if (docSig() !== ui.docSig) { paintDocument(); return; }
  for (const ed of ui.eds.values()) {
    if (!docMode(ed.kind) || ed.saving || itemHash(ed.kind, ed.id) === ed.base || !cardEl(ed)) continue;
    if (ed.dirty) { ed.conflict = { current: clone(currentItem(ed.kind, ed.id)) }; paintItem(ed); }
    else { resetEd(ed); paintItem(ed, { flash: true }); }
  }
}

// ---- scrolling: keep the place across repaints, jump to a card, mark the one in view ----
const docTopGap = () => (($("#editor .doc-top") || {}).offsetHeight || 0) + 8;
const blockKey = (x) => x.dataset.key || "sec:" + x.dataset.sec;
function docBlocks() { return [...$("#editor").querySelectorAll(".doc-card, .doc-sec, .doc-fold")]; }
function docAnchor() {
  const mid = $("#editor");
  if (!mid.querySelector(".doc-wrap")) return null;
  const top = mid.getBoundingClientRect().top;
  const el = docBlocks().find((x) => x.getBoundingClientRect().bottom > top + docTopGap());
  if (!el) return null;
  return { key: blockKey(el), off: el.getBoundingClientRect().top - top, scroll: mid.scrollTop };
}
// in a long library the cards around the place gone to are laid out first: a height only guessed would move the place
function layOutAround(el) {
  const mid = $("#editor"), reach = 2 * mid.clientHeight;
  if (!el.closest(".many-cards")) return;
  for (let round = 0; round < 20; round++) {
    const at = el.getBoundingClientRect();
    const near = [...mid.querySelectorAll(".doc-card")].filter((x) => {
      if (x.style.contentVisibility) return false;
      const r = x.getBoundingClientRect();
      return r.bottom > at.top - reach && r.top < at.bottom + reach;
    });
    if (!near.length) return;
    for (const x of near) x.style.contentVisibility = "visible";
  }
}
function restoreAnchor(a) {
  const mid = $("#editor");
  const el = docBlocks().find((x) => blockKey(x) === a.key);
  if (!el) { mid.scrollTop = a.scroll; return; }
  layOutAround(el);
  mid.scrollTop += el.getBoundingClientRect().top - mid.getBoundingClientRect().top - a.off;
}
function scrollToCard(ed) {
  const card = cardEl(ed);
  if (!card) return;
  const mid = $("#editor");
  layOutAround(card);
  mid.scrollTop = ed.kind === "profile" ? 0 : mid.scrollTop + card.getBoundingClientRect().top - mid.getBoundingClientRect().top - docTopGap();
  ui.here = ed.key;
  paintHere();
}
// the card under the top of the document, marked in the outline
let spyFrame = 0;
function spyNow() {
  cancelAnimationFrame(spyFrame);
  spyFrame = requestAnimationFrame(() => {
    const mid = $("#editor");
    if (!docMode() || !mid.querySelector(".doc-wrap")) return;
    const top = mid.getBoundingClientRect().top + docTopGap() + 24;
    const cards = [...mid.querySelectorAll(".doc-card, .doc-fold")];
    const cur = cards.filter((c) => c.getBoundingClientRect().top <= top).pop() || cards[0];
    const key = cur ? cur.dataset.key : null;
    if (key !== ui.here) { ui.here = key; paintHere(); }
  });
}
function paintHere() {
  for (const el of document.querySelectorAll("#library .here, .outline-pop .here")) el.classList.remove("here");
  const strip = $("#editor .os-here");
  if (strip) strip.textContent = hereName();
  if (!ui.here || !docMode()) return;
  for (const el of document.querySelectorAll(`#library [data-key="${CSS.escape(ui.here)}"], .outline-pop [data-key="${CSS.escape(ui.here)}"]`)) el.classList.add("here");
}
function hereName() {
  const [kind, id] = (ui.here || "profile:").split(":");
  if (kind === "profile") return t("Profile");
  const e = entryById(id);
  return e ? display(e.title) || t("(untitled)") : "";
}

// ---- the outline: pinned as a rail, or collapsed into a strip that opens it on hover ----
// a narrow window has no room for the rail beside the document: the strip, without touching the choice
const outlinePinned = () => !NARROW.matches && (tight() ? store("outline") === "rail" : store("outline") !== "strip");
// with the chat and the preview both open, a window just wide enough for three columns leaves the document 210px
// beside the rail: the strip there too, unless the rail is pinned by hand in such a window
const TIGHT = matchMedia("(max-width: 1229px)");
const tight = () => TIGHT.matches && W.chat === "on" && previewShown();
function fitOutline() {
  const want = outlinePinned() ? "rail" : "strip";
  if (document.body.dataset.outline === want) return;
  document.body.dataset.outline = want;
  if (!S) return;
  closeFloat();
  renderLibrary();
  if (docMode()) paintDocument(); else paintEditor({ keepScroll: true });
}
TIGHT.addEventListener("change", fitOutline);
NARROW.addEventListener("change", () => {
  if (chatFloats()) document.body.dataset.chatFloat = "closed";
  else delete document.body.dataset.chatFloat;
  paintChatToggle();
  document.body.dataset.outline = outlinePinned() ? "rail" : "strip";
  closeFloat();
  renderLibrary();
  if (docMode()) paintDocument(); else paintEditor({ keepScroll: true });
});
function setOutline(pinned) {
  store("outline", !pinned ? "strip" : tight() ? "rail" : null);
  document.body.dataset.outline = pinned ? "rail" : "strip";
  closeFloat();
  renderLibrary();
  if (docMode()) paintDocument(); else paintEditor({ keepScroll: true });
}
function outlineStrip() {
  if (outlinePinned()) return null;
  let timer = 0;
  const btn = h("button", { class: "outline-strip", "aria-haspopup": "dialog", "aria-label": t("Outline"),
    onclick: () => openOutline(btn),
    onmouseenter: () => { timer = setTimeout(() => openOutline(btn), 180); },
    onmouseleave: () => clearTimeout(timer) },
  icon("outline"), h("span", { class: "os-label" }, t("Outline")), h("span", { class: "os-here" }, hereName()), icon("chev"));
  return btn;
}
function openOutline(anchor) {
  if (Float.cur && Float.cur.panel.classList.contains("outline-pop")) return;
  const panel = h("div", { class: "outline-pop", role: "dialog", "aria-label": t("Outline") }, outlineRows({ pop: true }));
  panel.addEventListener("mouseleave", (e) => { if (!panel.contains(e.relatedTarget) && !anchor.contains(e.relatedTarget)) closeFloat(); });
  openFloat(anchor, panel, { minWidth: 320, align: "start" });
  paintHere();
}

// the preview on the right, hidden for room (back from the same button, here or in the top bar)
const previewShown = () => store("preview") !== "off";
function setPreview(on) {
  store("preview", on ? null : "off");
  document.body.dataset.preview = on ? "on" : "off";
  fitOutline();
  for (const b of document.querySelectorAll(".preview-toggle")) { b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); }
  if (on) { if (typeof applyZoom === "function") applyZoom(); scheduleRender(0); }
}
function previewToggle() {
  const on = previewShown();
  return h("button", { class: "btn ghost sm preview-toggle" + (on ? " on" : ""), "aria-pressed": String(on),
    title: on ? t("Hide the preview (more room for the resume)") : t("Show the preview"), onclick: () => setPreview(!previewShown()) },
  icon("panelRight"), h("span", { class: "lbl" }, t("Preview")));
}

function langSwitch() {
  if (langs().length <= 1) return null;
  return h("div", { class: "seg", title: t("Which language you are editing (the preview's language is switched above the preview)") }, langs().map((l) =>
    h("button", { class: l === ui.editLang ? "on" : "", "aria-pressed": String(l === ui.editLang), onclick: () => {
      if (l === ui.editLang) return;
      ui.editLang = l;
      paintEditor({ keepScroll: true });   // every card shows the language being edited
      // always: a render under way measures the language that was being edited when it began, so waiting for it left
      // this one unmeasured (CI, 2026-12-23); one measured before an edit is out of date. Unchanged, it comes back at once
      measureEditLang(ui.subsetId);
    } }, langShort(l))));
}

// `fold`: a key; the card folds from its title, and stays folded (every card with that key) until opened again.
// `count`: a number shown beside the title, the way the tabs show theirs.
function card(title, sub, body, { cls = "", actions = null, fold = "", count = null } = {}) {
  const folded = !!fold && store("fold:" + fold) === "1";
  const head = [h("h3", null, title), count != null && h("span", { class: "card-n" }, typeof count === "number" ? num(count) : String(count)), sub && h("span", { class: "sub" }, sub)];
  const sec = h("section", { class: "card " + cls + (fold ? " card-foldable" : "") + (folded ? " folded" : "") },
    h("div", { class: "card-h" },
      fold ? h("button", { class: "card-fold", "aria-expanded": String(!folded), title: folded ? t("Show") : t("Hide"),
        onclick: (e) => {
          // folded from its stuck head (the card's top scrolled away above it): the folded card is brought back to
          // where the head was, or it would vanish above the view and the page would seem to jump
          const headEl = e.currentTarget.parentElement;
          const was = headEl.getBoundingClientRect().top;
          const stuck = sec.getBoundingClientRect().top < was - 1;
          const now = sec.classList.toggle("folded");
          const sc = now && stuck && sec.closest(".hunt-scroll");   // exactly there: scrollIntoView keeps scroll-padding
          if (sc) sc.scrollTop += sec.getBoundingClientRect().top - was;
          e.currentTarget.setAttribute("aria-expanded", String(!now));
          e.currentTarget.title = now ? t("Show") : t("Hide");
          store("fold:" + fold, now ? "1" : null);
        } }, icon("down"), head) : head,
      h("span", { class: "spacer" }), actions && h("span", { class: "card-acts" }, actions)),
    h("div", { class: "card-b" }, body));
  return sec;
}

// a text field bound to obj[key]; i18n fields store per-language values
// a month picked from a panel, never typed. The end also has two ticks under it (LinkedIn's way, so the state shows
// without opening anything): "present", and "expected" for an end month not reached yet; ticking one clears the other.
function monthField(label, e, key, after = null) {
  const isEnd = key === "end";
  const btn = h("button", { type: "button", class: "select month-pick", "data-key": key, "aria-haspopup": "dialog", "aria-expanded": "false", "aria-label": label });
  const opts = isEnd ? h("div", { class: "month-opts" }) : null;
  const tick = (on, text, onClick, id) => h("button", { type: "button", class: "check-row", role: "checkbox", "aria-checked": String(on), id, onclick: onClick },
    h("span", { class: "check" + (on ? " on" : "") }), text);
  const ed = edOf(e);
  const set = (change) => {
    change();
    touch(ed || undefined);
    if (btn.isConnected) paint(); else if (ed) paintItem(ed);   // the card was drawn anew while the panel was open
  };
  const paint = () => {
    if (after) after();
    const v = String(e[key] ?? "").trim(), now = isEnd && isPresent(v);
    const text = now ? t("Present") : v ? shortDate(v) : t("Pick a month");
    btn.replaceChildren(icon("calendar"), h("span", { class: "sel-label" + (v && !now ? "" : " ph") }, text), icon("chev"));
    if (!isEnd) return;
    opts.replaceChildren(
      tick(now, t("Present"), () => set(() => { if (now) e.end = ""; else { e.end = "present"; delete e.expected; } }), "end-present"),
      tick(!!e.expected, t("Expected"), () => set(() => { if (e.expected) delete e.expected; else { e.expected = true; if (now) e.end = ""; } }), "end-expected"));
    setTip(opts.lastChild, t("The end month isn't reached yet; the resume adds “(expected)”"));
  };
  paint();
  btn.onclick = () => (Float.cur && Float.cur.anchor === btn ? closeFloat()
    : openMonthPicker(btn, label, String(e[key] ?? ""), (v) => set(() => { e[key] = v; })));
  return h("div", { class: "field" }, h("label", null, label), btn, opts);
}
// "2024-01" after "2025-08": a slip of the picker the resume would print. Said, not refused.
function endsBeforeStart(e) {
  const [a, b] = [e.start, e.end].map((v) => String(v ?? "").match(/^(\d{4})(?:-(\d{1,2}))?/));
  if (!a || !b || isPresent(e.end)) return false;
  return +b[1] < +a[1] || +b[1] === +a[1] && !!a[2] && !!b[2] && +b[2] < +a[2];
}

// `yearOnly`: a year without a month can be picked too (some sites have only the year)
function openMonthPicker(anchor, label, value, pick, { yearOnly = false } = {}) {
  const cur = value.match(/^(\d{4})-(\d{1,2})/), known = value.match(/^\d{4}/), set = value && !isPresent(value);
  let year = known ? +known[0] : new Date().getFullYear();
  const fmt = new Intl.DateTimeFormat(document.documentElement.lang || "en", { month: "short" });
  const names = Array.from({ length: 12 }, (_, i) => fmt.format(new Date(2000, i, 1)));
  const choose = (v) => { pick(v); closeFloat(); anchor.focus({ preventScroll: true }); };   // the keyboard goes on from the field
  const panel = h("div", { class: "month-pop", role: "dialog", "aria-label": label });
  const draw = (focusSel) => {
    const months = names.map((n, i) => h("button", { type: "button", class: "mp-m" + (cur && +cur[1] === year && +cur[2] === i + 1 ? " on" : ""), "data-m": i,
      onclick: () => choose(`${year}-${String(i + 1).padStart(2, "0")}`) }, n));
    const grid = h("div", { class: "mp-grid" }, months);
    grid.onkeydown = (ev) => {   // arrows move between months; Enter picks (a button)
      const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -4, ArrowDown: 4 }[ev.key];
      const i = months.indexOf(document.activeElement);
      if (step === undefined || i < 0) return;
      ev.preventDefault();
      months[Math.max(0, Math.min(11, i + step))].focus();
    };
    const turn = (d) => { year += d; draw(d < 0 ? ".mp-prev" : ".mp-next"); };
    panel.replaceChildren(
      h("div", { class: "mp-head" },
        h("button", { type: "button", class: "btn icon sm ghost mp-prev", "aria-label": t("Previous year"), onclick: () => turn(-1) }, icon("chevLeft")),
        h("span", { class: "mp-year" }, String(year)),
        h("button", { type: "button", class: "btn icon sm ghost mp-next", "aria-label": t("Next year"), onclick: () => turn(1) }, icon("chevRight"))),
      grid,
      ...(set || yearOnly ? [h("div", { class: "mp-foot" },
        yearOnly && h("button", { type: "button", class: "btn sm ghost mp-only", onclick: () => choose(String(year)) }, t("{year} only", { year: String(year) })),
        set && h("button", { type: "button", class: "btn sm ghost", onclick: () => choose("") }, t("Clear")))] : []));
    if (focusSel) { const f = panel.querySelector(focusSel); if (f) f.focus({ preventScroll: true }); }
  };
  draw();
  openFloat(anchor, panel, { focus: panel.querySelector(".mp-m.on") || panel.querySelector(".mp-m") });
}

// a day picked from a panel, never typed (出生日期): days of a month; its header opens the months of the year, whose
// header opens twelve years a page, so a date decades back is three clicks, not one per year
function openDatePicker(anchor, label, value, pick, opts = {}) {
  const cur = value.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  const today = new Date();
  let year = cur ? +cur[1] : today.getFullYear(), month = cur ? +cur[2] - 1 : today.getMonth(), view = "days";
  const lang = document.documentElement.lang || "en";
  const monthName = new Intl.DateTimeFormat(lang, { month: "short" });
  const yearMonth = new Intl.DateTimeFormat(lang, { year: "numeric", month: "long" });
  const wd = new Intl.DateTimeFormat(lang, { weekday: "narrow" });
  const monday = !/^en-US/.test(lang);   // a week starts on Monday in China, Europe; on Sunday in the US
  const first = monday ? 1 : 0;
  const pad = (n) => String(n).padStart(2, "0");
  const choose = opts.into ? pick : (v) => { pick(v); closeFloat(); anchor.focus({ preventScroll: true }); };
  const panel = h("div", { class: "month-pop date-pop", role: "dialog", "aria-label": label });
  const keys = (cells, cols) => (ev) => {
    const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -cols, ArrowDown: cols }[ev.key];
    const i = cells.indexOf(document.activeElement);
    if (step === undefined || i < 0) return;
    ev.preventDefault();
    cells[Math.max(0, Math.min(cells.length - 1, i + step))].focus();
  };
  const head = (text, onTitle, prev, next, prevLabel, nextLabel) => h("div", { class: "mp-head" },
    h("button", { type: "button", class: "btn icon sm ghost mp-prev", "aria-label": prevLabel, onclick: prev }, icon("chevLeft")),
    onTitle ? h("button", { type: "button", class: "btn sm ghost mp-year dp-title", onclick: onTitle }, text) : h("span", { class: "mp-year" }, text),
    h("button", { type: "button", class: "btn icon sm ghost mp-next", "aria-label": nextLabel, onclick: next }, icon("chevRight")));
  const draw = (focusSel) => {
    let body, title;
    if (view === "days") {
      const start = (new Date(year, month, 1).getDay() - first + 7) % 7;
      const days = new Date(year, month + 1, 0).getDate();
      const cells = Array.from({ length: days }, (_, i) => {
        const v = `${year}-${pad(month + 1)}-${pad(i + 1)}`;
        return h("button", { type: "button", class: "mp-m dp-d" + (value === v ? " on" : "") + (today.getFullYear() === year && today.getMonth() === month && today.getDate() === i + 1 ? " today" : ""),
          "data-d": i + 1, onclick: () => choose(v) }, String(i + 1));
      });
      const grid = h("div", { class: "dp-grid" },
        Array.from({ length: 7 }, (_, i) => h("span", { class: "dp-wd" }, wd.format(new Date(2024, 0, 7 + first + i)))),
        Array.from({ length: start }, () => h("span")), cells);
      grid.onkeydown = keys(cells, 7);
      const turn = (d) => { month += d; if (month < 0) { month = 11; year -= 1; } if (month > 11) { month = 0; year += 1; } draw(d < 0 ? ".mp-prev" : ".mp-next"); };
      title = head(yearMonth.format(new Date(year, month, 1)), () => { view = "months"; draw(".dp-title"); }, () => turn(-1), () => turn(1), t("Previous month"), t("Next month"));
      body = grid;
    } else if (view === "months") {
      const cells = Array.from({ length: 12 }, (_, i) => h("button", { type: "button", class: "mp-m" + (i === month ? " on" : ""), "data-m": i,
        onclick: () => { month = i; view = "days"; draw(".dp-d"); } }, monthName.format(new Date(2000, i, 1))));
      body = h("div", { class: "mp-grid" }, cells);
      body.onkeydown = keys(cells, 4);
      title = head(String(year), () => { view = "years"; draw(".dp-title"); }, () => { year -= 1; draw(".mp-prev"); }, () => { year += 1; draw(".mp-next"); }, t("Previous year"), t("Next year"));
    } else {
      const from = year - (((year % 12) + 12) % 12);
      const cells = Array.from({ length: 12 }, (_, i) => h("button", { type: "button", class: "mp-m" + (from + i === year ? " on" : ""),
        onclick: () => { year = from + i; view = "months"; draw(".mp-m.on"); } }, String(from + i)));
      body = h("div", { class: "mp-grid" }, cells);
      body.onkeydown = keys(cells, 4);
      title = head(`${from} – ${from + 11}`, null, () => { year -= 12; draw(".mp-prev"); }, () => { year += 12; draw(".mp-next"); }, t("Previous years"), t("Next years"));
    }
    panel.replaceChildren(title, body,
      ...(value ? [h("div", { class: "mp-foot" }, h("button", { type: "button", class: "btn sm ghost", onclick: () => choose("") }, t("Clear")))] : []));
    const f = focusSel && panel.querySelector(focusSel);
    if (f) f.focus({ preventScroll: true });
  };
  draw();
  if (opts.into) { opts.into.replaceChildren(panel); return; }   // in a panel already open: only one floats at a time
  openFloat(anchor, panel, { ...opts, focus: panel.querySelector(".dp-d.on") || panel.querySelector(".dp-d.today") || panel.querySelector(".dp-d") });
}

// a time of day (HH:MM), in the same panel: a box to type one (9, 930, 9:30, 21.30) over a list every 15 minutes,
// the way calendar apps offer it; the list opens at the time set, or at 09:00
function parseTime(s) {
  const m = String(s || "").trim().match(/^(\d{1,2})(?:[:：.\s]?(\d{2}))?$/);
  if (!m) return null;
  const hh = +m[1], mm = m[2] ? +m[2] : 0;
  return hh < 24 && mm < 60 ? `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}` : null;
}
function openTimePicker(anchor, label, value, pick, opts = {}) {
  const choose = (v) => { pick(v); closeFloat(); anchor.focus({ preventScroll: true }); };
  const times = Array.from({ length: 96 }, (_, i) => `${String(Math.floor(i / 4)).padStart(2, "0")}:${String((i % 4) * 15).padStart(2, "0")}`);
  const cells = times.map((v) => h("button", { type: "button", class: "mp-m tp-t" + (v === value ? " on" : ""), "data-t": v, onclick: () => choose(v) }, v));
  const list = h("div", { class: "tp-list", role: "group", "aria-label": label }, cells);
  list.onkeydown = (ev) => {
    const step = { ArrowUp: -1, ArrowDown: 1, PageUp: -4, PageDown: 4 }[ev.key];
    const i = cells.indexOf(document.activeElement);
    if (step === undefined || i < 0) return;
    ev.preventDefault();
    if (i + step < 0) { typed.focus(); return; }
    cells[Math.min(cells.length - 1, i + step)].focus();
  };
  const typed = h("input", { type: "text", class: "tp-type", value, placeholder: t("Type a time, e.g. 14:30"), spellcheck: "false", autocomplete: "off",
    inputmode: "numeric", "aria-label": label });
  typed.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.isComposing) {
      ev.preventDefault();
      const v = typed.value.trim() ? parseTime(typed.value) : "";
      if (v === null) { typed.classList.add("bad"); typed.select(); return; }
      choose(v);
    }
    if (ev.key === "ArrowDown") { ev.preventDefault(); (list.querySelector(".tp-t.on") || list.querySelector(".tp-t.near") || cells[0]).focus(); }
  });
  typed.addEventListener("input", () => {
    typed.classList.remove("bad");
    const v = parseTime(typed.value);   // the list follows what is typed
    for (const c of cells) c.classList.toggle("near", !!v && c.dataset.t === v.slice(0, 3) + String(Math.floor(+v.slice(3) / 15) * 15).padStart(2, "0"));
    const n = list.querySelector(".tp-t.near");
    if (n) list.scrollTop = n.offsetTop - list.clientHeight / 2 + n.offsetHeight / 2;
  });
  const panel = h("div", { class: "month-pop time-pop", role: "dialog", "aria-label": label }, typed, list,
    ...(value ? [h("div", { class: "mp-foot" }, h("button", { type: "button", class: "btn sm ghost", onclick: () => choose("") }, t("Clear")))] : []));
  openFloat(anchor, panel, { ...opts, focus: typed });
  const at = list.querySelector(".tp-t.on") || list.querySelector('[data-t="09:00"]');
  list.scrollTop = at.offsetTop - list.clientHeight / 2 + at.offsetHeight / 2;
  typed.select();
}

// a field that holds a date (YYYY-MM-DD) or a time (HH:MM), picked from the panels above. It behaves like the input
// it replaces: .value reads and sets, a pick fires "change"
function pickerField(kind, { value = "", label, placeholder, cls = "", id } = {}) {
  const isDate = kind === "date";
  const btn = h("button", { type: "button", class: "select month-pick pick-field " + cls, id, "aria-haspopup": "dialog", "aria-expanded": "false", "aria-label": label });
  let v = value || "";
  const paint = () => {
    const d = isDate && /^(\d{4})-(\d{2})-(\d{2})$/.exec(v);
    const text = d ? new Intl.DateTimeFormat(document.documentElement.lang || "en", { dateStyle: "medium" }).format(new Date(+d[1], +d[2] - 1, +d[3])) : v;
    btn.replaceChildren(icon(isDate ? "calendar" : "clock"), h("span", { class: "sel-label" + (v ? "" : " ph") }, text || placeholder || (isDate ? t("Pick a date") : t("Pick a time"))), icon("chev"));
  };
  Object.defineProperty(btn, "value", { get: () => v, set: (x) => { v = x || ""; paint(); } });
  paint();
  btn.onclick = () => {
    if (Float.cur && Float.cur.anchor === btn) { closeFloat(); return; }
    (isDate ? openDatePicker : openTimePicker)(btn, label, v, (x) => { if (x !== v) { v = x; paint(); btn.dispatchEvent(new Event("change")); } });
  };
  return btn;
}

function tfield(label, obj, key, { i18n = false, multiline = false, placeholder = "", rows = 2, hint = "", link = false, extra = null } = {}) {
  const val = i18n ? getT(obj[key], ui.editLang) : (obj[key] ?? "");
  const onInput = (ev) => { obj[key] = i18n ? setT(obj[key], ui.editLang, ev.target.value) : ev.target.value; touch(); };
  const attrs = { placeholder, oninput: onInput, "data-key": key, spellcheck: "false", "aria-label": label };
  const input = multiline ? h("textarea", { ...attrs, rows }, val) : h("input", { ...attrs, value: val });
  const neutral = i18n && langs().length > 1 && isNeutral(obj[key]) && obj[key];
  const tag = i18n && langs().length > 1
    ? h("span", { class: "lang-tag" + (neutral ? " neutral" : ""), title: neutral ? t("Every language shares this text for now; once edited, each language keeps its own") : "" }, neutral ? t("Shared") : langShort(ui.editLang))
    : null;
  return h("div", { class: "field" }, h("label", null, label, tag, hint && h("span", { class: "hint" }, hint), extra), link ? linkOpen(input) : input);
}

function entryForm(e = ui.draft, { out = false } = {}) {
  const sec = sectionById(e.section);
  const isList = sec && sec.kind === "list";
  e.bullets = e.bullets || [];
  e.tech = e.tech || [];
  e.evidence = e.evidence || [];
  const parts = [];

  const ai = ui.ai[e.id];
  if (ai && ai.done) parts.push(aiDiff(e.id));

  const more = h("button", { class: "btn icon sm ghost", title: t("More"), "aria-label": t("More"), onclick: (ev) => openMenu(ev.currentTarget, [
    out && { label: t("Fold it again"), icon: "up", onClick: () => { ui.docOpen.delete(e.id); paintDocument(); } },
    { label: t("Delete this entry"), icon: "trash", danger: true, onClick: () => deleteEntry(e.id) }], { align: "end" }) }, icon("more"));
  parts.push(h("div", { class: "ed-head" }, h("h2", null, display(e.title) || t("(untitled)")), h("span", { class: "id" }, entryLabel(entryById(e.id) || e)),
    out && h("span", { class: "chip chip-name", title: t("not in “{name}”", { name: subsetName(subset()) }) }, t("not in “{name}”", { name: subsetName(subset()) })),
    h("span", { class: "spacer" }), more));

  const secSel = uiSelect({
    options: sections().map((s) => ({ value: s.id, label: display(s.title) || s.id, hint: s.kind === "list" ? t("List") : t("Timeline") })),
    value: e.section, cls: "field-select", label: t("Section"),
    onChange: (v) => { e.section = v; touch(); buildEditorKeepDraft(); },
  });
  secSel.el.setAttribute("data-key", "section");
  const basics = [
    h("div", { class: "field" }, h("label", null, t("Section")), secSel.el),
    tfield(isList ? t("Category") : t("Name"), e, "title", { i18n: true, placeholder: isList ? t("e.g. Programming languages") : t("Company / school / project") }),
  ];
  if (!isList) {
    const odd = h("p", { class: "month-odd hidden", role: "status" }, icon("alert"), t("The end month is before the start month"));
    const check = () => odd.classList.toggle("hidden", !endsBeforeStart(e));
    basics.push(
      h("div", { class: "grid2" }, tfield(t("Subtitle"), e, "subtitle", { i18n: true, placeholder: t("Position / degree / role"), extra: metaChip(e.id) }), tfield(t("Location"), e, "location", { i18n: true })),
      h("div", { class: "grid2 month-dates" }, monthField(t("Start"), e, "start", check), monthField(t("End"), e, "end", check)), odd,
      tfield(t("Link"), e, "link", { placeholder: "https://…", link: true }));
  }
  basics.push(techField(e));   // skills as chips, each with how well the user has it (skills.js)
  parts.push(card(t("Basics"), null, basics));

  if (!isList) parts.push(bulletsCard(e));

  // what only Claude reads, under the card: open unless folded by hand (remembered while the window is open)
  parts.push(h("details", { class: "fact-fold", open: !ui.factClosed.has(e.id) || null,
    ontoggle: (x) => { if (x.target.open) ui.factClosed.delete(e.id); else ui.factClosed.add(e.id); } },
  h("summary", null, icon("chevRight"), h("span", { class: "ff-t" }, t("Fact layer and project folders")),
    h("span", { class: "ff-sub" }, t("Only the AI sees this; it never appears on the resume")), h("span", { class: "ff-flag" }, factFlag(e.id))),
  h("div", { class: "card fact" }, h("div", { class: "card-b" },
    h("p", { class: "muted", style: "margin:0 0 10px;font-size:var(--fs-meta)" }, t("Write what really happened: what you did, what AI wrote, where the numbers come from, the details you wouldn't put on a resume. When the AI polishes, it stays within what this supports.")),
    tfield(t("What really happened / raw notes"), e, "notes", { multiline: true, rows: 6 }),
    evidenceEditor(e)))));
  // the interview questions come last: they build on everything above it (bullets, notes, the project)
  parts.push(interviewRow(e));
  return parts;
}

function factFlag(id) {
  const st = (ui.evidence[id] || {}).state;
  return st === "changed" ? h("span", { class: "chip new" }, t("new progress")) : st === "missing" ? h("span", { class: "chip bad" }, t("a folder is missing")) : null;
}

// ---------------------------------------------------------------- interview questions
// entry.interview: [{q, a, status?, follow_ups: [{q, a, follow_ups…}]}], private like the notes. They are prepared in
// the Interviews workspace (web/interview.js); under the card, one line says how many there are and opens them there.
function interviewRow(e) {
  const list = e.interview || [];
  const ready = list.filter((q) => q.status === "ready").length;
  const sum = list.length ? t("{n} question", { n: list.length }, "{n} questions") + " · " + t("{n} prepared", { n: ready })
    : t("No questions yet");
  return h("div", { class: "iv-row-link", "data-aid": "mock" },
    icon("chat"), h("span", { class: "ff-t" }, t("Interview questions")), h("span", { class: "ff-sub" }, sum),
    h("span", { class: "spacer" }),
    h("button", { class: "btn sm iv-open", onclick: () => openEntryInterview(e.id),
      title: t("What an interviewer will ask about this entry, and your answers, in Interviews") },
    list.length ? t("Open in Interviews") : t("Prepare in Interviews"), icon("chevRight")));
}

// ---------------------------------------------------------------- bullets
const otherLang = (l) => langs().find((x) => x !== l) || l;

function bulletsCard(e) {
  const L = ui.editLang;
  const aiBtn = h("button", { class: "btn sm ghost ai-btn", "aria-haspopup": "menu", "data-ai": "entry:" + e.id, disabled: !ui.chat.available,
    title: ui.chat.available ? "" : missingAgentText(), onclick: (ev) => openAiMenu(ev.currentTarget, e) }, icon("sparkle"), t("Ask AI…"), icon("chev"));
  return card(t("Bullets"), langs().length > 1 ? t("Editing {lang}", { lang: langName(L) }) : null,
    [h("div", { class: "bullet-notes", "data-aid": "bullet-notes" }, bulletNotes(e)), bulletsEditor(e)], { actions: aiBtn, cls: "bullets-card" });
}

// what the line measurement and the bilingual check say about this entry, with one-click fixes
function bulletNotes(e) {
  const L = ui.editLang;
  const out = [];
  if (langs().length > 1 && missingIn(e, L)) {
    out.push(noteBar("translate", t("Some text has no {lang} yet", { lang: langName(L) }),
      ui.chat.available && h("button", { class: "btn sm", "data-ai": "entry:" + e.id, onclick: () => aiEntry("translate", e.id, { target: L }) }, icon("sparkle"), t("Let AI write the {lang} version", { lang: langName(L) }))));
  }
  const m = measuredFor(e.id, L);
  // only bullets written in this language: an untranslated one is flagged as missing instead
  const off = entryOffLine(e, m, L);
  const metaOffs = metaProblems(L, e.id);   // the subtitle and tech line too: the button covers it
  if (off.length || metaOffs.length) {
    out.push(noteBar("compress", [off.length && offLineText(off), ...metaOffs.map((x) => t("{line}: {state}", { line: metaName(x.kind), state: x.off === "short" ? t("too short (under {lo}%)", { lo: pctOf(lineRange()[0]) }) : t("over one line") }))].filter(Boolean).join(t(", ")),
      ui.chat.available && h("button", { class: "btn sm", "data-ai": "entry:" + e.id, onclick: () => aiEntry("fit", e.id, { lang: L }) }, icon("sparkle"), t("Let AI adjust the length")), "warn"));
  } else if (m === null && e.bullets.some((b) => getT(b, L))) {
    out.push(h("div", { class: "note-line" }, icon("alert"), isAll() ? t("This entry's section is hidden, so it isn't in the preview and its lines can't be measured.") : t("This entry isn't ticked in “{job}”, so it isn't in the preview and its lines can't be measured.", { job: subsetName(subset()) })));
  }
  return out;
}

// one entry's bullets off their line (too long or too short), written in this language
function entryOffLine(e, m, L) {
  return m ? Object.entries(m).filter(([i, x]) => offLine(x) && bulletState(e.bullets[i], L) === "ok").map(([i, x]) => ({ index: +i, short: isShort(x), ...x })) : [];
}

const NOTE_TIPS = {
  translate: "Missing parts show another language on this language's resume for now; once written, each bullet shows how many lines it takes",
  compress: "Measured with the preview's template, font size and margins; measured again after every edit or layout change",
};
function noteBar(ic, text, action, tone = "") {
  return h("div", { class: "note-bar " + tone }, icon(ic), h("span", { class: "nb-text", title: t(NOTE_TIPS[ic]) }, text), action);
}

function bulletState(b, L) {
  if (langs().length < 2 || !(b && typeof b === "object")) return "ok";
  const others = Object.entries(b).some(([k, x]) => k !== L && x);
  if (!(L in b)) return others ? "missing" : "ok";
  return b[L] === "" && others ? "hidden" : "ok";
}

function lineChip(i, m, st) {
  if (st === "missing") return h("span", { class: "line-chip gap", "data-line": i, title: t("No {lang} yet; the resume shows another language for now", { lang: langName(ui.editLang) }) }, t("No {lang}", { lang: langShort(ui.editLang) }));
  if (st === "hidden") return h("span", { class: "line-chip off", "data-line": i, title: t("This bullet only appears on the other languages' resumes") }, t("Hidden"));
  const x = m && m[i];
  if (!x) return h("span", { class: "line-chip none", "data-line": i });
  const pct = Math.round(x.fill * 100);
  const [lo, hi] = lineRange();
  const lines = t("{n} line", { n: x.n }, "{n} lines");
  const off = offRange(x);
  if (off === "long") return h("span", { class: "line-chip long", "data-line": i, title: t("The text is {pct}% of a line; the most allowed is {hi}% (set under Layout)", { pct, hi: pctOf(hi) }) }, x.n > 1 ? lines : t("Too long"));
  if (off === "short") return h("span", { class: "line-chip short", "data-line": i, title: t("The text is {pct}% of a line; the least allowed is {lo}% (set under Layout). Add substance from the fact layer (scale, how, result) or merge it with a related bullet", { pct, lo: pctOf(lo) }) }, t("Short"));
  const full = x.n === 1 && x.fill > 0.93;
  return h("span", { class: "line-chip ok" + (full ? " tight" : ""), "data-line": i, title: t("{lines}, the text is {pct}% of a line: within {lo}–{hi}%", { lines, pct, lo: pctOf(lo), hi: pctOf(hi) }) }, full ? t("Full") : lines);
}

function bulletsEditor(e) {
  const L = ui.editLang, O = otherLang(L);
  const box = h("div", { class: "bullets-box", "data-aid": "bullets" });
  // `at`, `label`: the bullet and the button of it that keep the keyboard
  const redraw = (at = null, label = "") => {
    const fresh = bulletsEditor(e);
    box.replaceWith(fresh);
    markActive();
    const row = at == null ? null : fresh.querySelectorAll(".bullet")[Math.min(at, e.bullets.length - 1)];
    const btns = row ? [...row.querySelectorAll(".b-tools button")] : [];
    // at the end of the list the same button is off: the one that moves it back is next
    const to = [label, t("Move up"), t("Move down")].map((x) => btns.find((b) => b.getAttribute("aria-label") === x)).find((b) => b && !b.disabled) || btns.find((b) => !b.disabled);
    if (to) to.focus({ preventScroll: true });
  };
  const m = measuredFor(e.id, L);
  e.bullets.forEach((b, i) => {
    const st = bulletState(b, L);
    const otherText = b && typeof b === "object" ? b[O] || "" : "";
    const ph = st === "missing" ? `${langShort(O)}: ${otherText}` : st === "hidden" ? t("Not shown on the {lang} resume ({other}: {text})", { lang: langName(L), other: langShort(O), text: otherText }) : "";
    const ta = h("textarea", { rows: 1, spellcheck: "false", "data-bullet": i, "aria-label": t("Bullet {n}", { n: i + 1 }), placeholder: ph, class: st !== "ok" ? "is-" + st : null,
      oninput: (ev) => { e.bullets[i] = setT(e.bullets[i], L, ev.target.value); touch(); } }, getT(b, L));
    const bilingual = langs().length > 1 && b && typeof b === "object";
    box.append(h("div", { class: "bullet" + (st !== "ok" ? " " + st : "") }, h("span", { class: "dot" }), ta, lineChip(i, m, st),
      h("div", { class: "b-tools" },
        bilingual && (st === "hidden"
          ? h("button", { class: "btn icon sm ghost", title: t("Put it back on the {lang} resume", { lang: langName(L) }), onclick: () => { delete e.bullets[i][L]; touch(); redraw(); } }, icon("undo"))
          : h("button", { class: "btn icon sm ghost", title: t("Leave this bullet off the {lang} resume (the other languages keep it)", { lang: langName(L) }), onclick: () => { e.bullets[i] = { ...e.bullets[i], [L]: "" }; touch(); redraw(); } }, icon("x"))),
        h("button", { class: "btn icon sm ghost", title: t("Move up"), disabled: i === 0, onclick: () => { [e.bullets[i - 1], e.bullets[i]] = [e.bullets[i], e.bullets[i - 1]]; touch(); redraw(i - 1, t("Move up")); } }, icon("up")),
        h("button", { class: "btn icon sm ghost", title: t("Move down"), disabled: i === e.bullets.length - 1, onclick: () => { [e.bullets[i + 1], e.bullets[i]] = [e.bullets[i], e.bullets[i + 1]]; touch(); redraw(i + 1, t("Move down")); } }, icon("down")),
        h("button", { class: "btn icon sm ghost danger", title: langs().length > 1 ? t("Delete this bullet (in every language)") : t("Delete this bullet"), onclick: () => { e.bullets.splice(i, 1); touch(); redraw(); } }, icon("trash")))));
  });
  if (!e.bullets.length) {
    const hasEvidence = (e.evidence || []).length;
    box.append(h("p", { class: "muted", style: "margin:0 0 8px" }, hasEvidence
      ? t("No bullets yet. A project folder is linked, so the AI can read the project first and draft them.")
      : t("No bullets yet. Write them yourself, or fill in the fact layer below and link a project folder, then let the AI draft them.")));
  }
  // the box serves both menu items: "rewrite" (every language, from the whole project) or "polish" (this language)
  const runBox = () => { const mode = (instr.closest(".polish-box") || {}).dataset?.mode === "rewrite" ? "rewrite" : "polish"; aiEntry(mode, e.id, { text: instr.value, lang: L }); };
  const instr = h("input", { placeholder: t("Extra instructions (optional), e.g. stress the architecture; the second bullet overclaims"), spellcheck: "false",
    onkeydown: (ev) => { if (ev.key === "Enter" && !ev.isComposing) runBox(); } });
  box.append(
    h("div", { class: "row wrap" },
      h("button", { class: "btn sm", onclick: () => { e.bullets.push(langs().length > 1 ? { [L]: "" } : ""); /* the other languages show as missing until written */ touch(); redraw(); setTimeout(() => { const ta = document.querySelectorAll("#bullets textarea"); if (ta.length) ta[ta.length - 1].focus(); }, 0); } }, icon("plus"), t("Add bullet")),
      h("span", { class: "muted", style: "font-size:var(--fs-meta)" }, t("Supports **bold**, *italic*, [text](link)"))),
    h("div", { class: "polish-box hidden", "data-aid": "polish-box" }, instr,
      h("button", { class: "btn primary sm", "data-ai": "entry:" + e.id, onclick: runBox }, icon("sparkle"), h("span", { class: "polish-go" }, t("Polish")))));
  return box;
}

function openAiMenu(anchor, e) {
  const L = ui.editLang, bilingual = langs().length > 1;
  const m = measuredFor(e.id, L);
  const long = entryOffLine(e, m, L).length;
  const ev = ui.evidence[e.id] || {};
  const changed = ev.state === "changed" || ev.state === "new";
  const empty = !e.bullets.some((b) => getT(b, L));
  // the card may be drawn anew right then (an autosave's echo): the box is looked up again a frame later, never
  // read from nothing (a slow machine hit "Cannot read properties of null")
  const openBox = (mode, go) => {
    const open = () => {
      const box = $("#polish-box"); if (!box) return false;
      box.dataset.mode = mode; $(".polish-go", box).textContent = go;
      box.classList.remove("hidden"); $("input", box).focus(); return true;
    };
    if (!open()) requestAnimationFrame(open);
  };
  openMenu(anchor, [
    // the languages are not paired bullet by bullet, so a rewrite plans them all again (user, 2026-12-17)
    { label: empty ? t("Draft bullets") : bilingual ? t("Rewrite in every language") : t("Rewrite the entry"),
      hint: t("reads the whole project first"), icon: "sparkle",
      onClick: () => openBox("rewrite", empty ? t("Draft") : t("Rewrite")) },
    !empty && { label: bilingual ? t("Polish the {lang} bullets", { lang: langName(L) }) : t("Polish bullets"), hint: t("extra instructions welcome"), icon: "sparkle",
      onClick: () => openBox("polish", t("Polish")) },
    ...(bilingual ? langs().map((l) => ({ label: t("Write the {lang} version", { lang: langName(l) }), hint: t("rewritten the way a {lang} resume reads", { lang: langName(l) }), icon: "translate", onClick: () => aiEntry("translate", e.id, { target: l }) })) : []),
    { label: t("Adjust bullet length"), hint: long ? t("{n} bullet", { n: long }, "{n} bullets") : t("All within the range"), icon: "compress", disabled: !long, onClick: () => aiEntry("fit", e.id, { lang: L }) },
    "sep",
    { label: t("Update from project progress"), hint: ev.state === "changed" ? t("changed") : ev.state === "new" ? t("not read yet") : (e.evidence || []).length ? t("no changes") : t("no folder linked"),
      icon: "refresh", disabled: !changed, onClick: () => aiEntry("sync", e.id) },
  ], { align: "end", focusFirst: true });
}

// ---------------------------------------------------------------- evidence: project folders
function pickStart(e) {
  const last = (e.evidence || []).slice(-1)[0] || entries().flatMap((x) => x.evidence || []).slice(-1)[0];
  if (last) return last.replace(/[\\/][^\\/]*[\\/]?$/, "") || last;
  return ((doc().settings || {}).project_roots || [])[0] || "";
}

// a path chosen or typed for an entry: into its draft as it is now, whatever changed or was opened while the dialog was up
async function putEvidence(id, add) {
  const ed = entryById(id) ? edFor("entry", id) : null;
  if (!ed || !ed.draft) { toast(t("This entry no longer exists"), { warn: true }); return; }
  ed.draft.evidence = ed.draft.evidence || [];
  add(ed.draft.evidence);
  touch(ed);
  paintItem(ed);
  await saveItem(ed);
  checkEvidence(true);
}

async function addEvidence(e, kind, replaceIndex = null) {
  const id = e.id, old = replaceIndex != null ? e.evidence[replaceIndex] : null;
  let r;
  try { r = await api("POST", "/api/pick", { kind, initial: old != null ? old : pickStart(e) }); }
  catch (err) { toast(err.message); return; }
  if (!r.paths.length) return;
  await putEvidence(id, (list) => {
    if (old != null && list.includes(old)) list.splice(list.indexOf(old), 1, r.paths[0]);
    else for (const p of r.paths) if (!list.includes(p)) list.push(p);
  });
}

async function typeEvidence(e) {
  const id = e.id;
  const p = await modal({ title: t("Type a path"), message: t("The full path of a folder or file. “Choose project folder” is usually easier."), input: "", placeholder: "D:/Projects/quiz-app", ok: t("Add") });
  if (!p) return;
  const clean = p.trim().replace(/^["']|["']$/g, "");
  if (clean) await putEvidence(id, (list) => { if (!list.includes(clean)) list.push(clean); });
}

function changeSummary(c) {
  if (!c) return t("changed");
  const parts = [];
  if (c.commits) parts.push(t("{n} new commit", { n: c.commits }, "{n} new commits"));
  if (c.rewritten) parts.push(t("git history changed"));
  if (c.uncommitted) parts.push(t("{n} uncommitted file", { n: c.uncommitted }, "{n} uncommitted files"));
  if (c.counts) { const n = c.counts.reduce((a, b) => a + b, 0); if (n) parts.push(t("{n} file changed", { n }, "{n} files changed")); }
  return parts.join(t(", ")) || t("changed");
}

function evidenceRow(e, p, i, row) {
  const name = p.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p;
  const st = row ? row.state : "checking";
  const kind = row && row.kind;
  const chip = {
    checking: h("span", { class: "ev-chip" }, t("Checking…")),
    same: h("span", { class: "ev-chip ok", title: row && row.synced_at ? t("The AI last read it {when}", { when: relTime(row.synced_at) }) : "" }, icon("check"), t("In sync")),
    new: h("span", { class: "ev-chip", title: t("The AI hasn't read it since it was added") }, t("Not read by the AI yet")),
    changed: h("span", { class: "ev-chip new" }, icon("refresh"), changeSummary(row && row.changes)),
    missing: h("span", { class: "ev-chip bad" }, icon("alert"), t("This path can't be found")),
  }[st];
  // what changed is the chip itself: a click unfolds the commits and files under the row
  const detail = st === "changed" && row.changes ? changeDetail(row.changes) : null;
  // kept by path: the form is drawn anew on every refresh and evidence check, which closed it under the reader
  ui.evOpen = ui.evOpen || new Set();
  if (detail && ui.evOpen.has(p)) detail.classList.remove("hidden");
  const status = detail
    ? h("button", { class: "ev-chip new ev-toggle", "aria-expanded": String(ui.evOpen.has(p)), title: t("See what changed"), onclick: (ev) => {
      const open = detail.classList.toggle("hidden") === false;
      if (open) ui.evOpen.add(p); else ui.evOpen.delete(p);
      ev.currentTarget.setAttribute("aria-expanded", String(open));
    } }, icon("refresh"), changeSummary(row.changes), icon("chev"))
    : chip;
  // one line under the name: where it is, and when it last changed
  const when = row && row.mtime ? t("last changed {when}", { when: relTime(row.mtime) }) : "";
  return h("div", { class: "ev-row " + st, "data-path": p },
    h("span", { class: "ev-ic" }, icon(kind === "git" ? "git" : kind === "file" ? "file" : "folder")),
    h("div", { class: "ev-main" },
      h("div", { class: "ev-name" }, h("b", null, name), status),
      h("div", { class: "ev-sub" }, h("span", { class: "ev-path", title: p }, p), when && h("span", { class: "ev-when" }, when)),
      detail),
    h("div", { class: "ev-tools" },
      h("button", { class: "btn icon sm ghost", title: t("Show in the file manager"), "aria-label": t("Show in the file manager"), disabled: st === "missing", onclick: () => api("POST", "/api/reveal-any", { path: p }) }, icon("external")),
      h("button", { class: "btn icon sm ghost", title: st === "missing" ? t("Choose this folder again") : t("Replace with another folder"), "aria-label": st === "missing" ? t("Choose this folder again") : t("Replace with another folder"), onclick: () => addEvidence(e, kind === "file" ? "files" : "folder", i) }, icon("folderOpen")),
      h("button", { class: "btn icon sm ghost danger", title: t("Remove (doesn't delete any files)"), "aria-label": t("Remove (doesn't delete any files)"), onclick: () => { e.evidence.splice(i, 1); touch(); buildEditorKeepDraft(); } }, icon("x"))));
}

function changeDetail(c) {
  const lines = [];
  if (c.log && c.log.length) lines.push(h("div", { class: "cd-head" }, t("New commits")), ...c.log.slice(0, 12).map((l) => h("div", { class: "cd-line" }, l)));
  if (c.log && c.log.length > 12) lines.push(h("div", { class: "cd-line muted" }, t("…and {n} more", { n: c.log.length - 12 })));
  for (const [k, label] of [["added", t("Added")], ["modified", t("Modified")], ["removed", t("Removed")]]) {
    if (c[k] && c[k].length) lines.push(h("div", { class: "cd-head" }, label), ...c[k].slice(0, 8).map((l) => h("div", { class: "cd-line" }, l)));
  }
  if (c.uncommitted) lines.push(h("div", { class: "cd-line muted" }, t("{n} more file has uncommitted changes", { n: c.uncommitted }, "{n} more files have uncommitted changes")));
  return h("div", { class: "change-detail hidden" }, lines);
}

function evidenceEditor(e) {
  const st = ui.evidence[e.id] || { paths: [] };
  const rows = Object.fromEntries((st.paths || []).map((r) => [r.path, r]));
  const box = h("div", { class: "evidence", "data-aid": "evidence" });
  const pending = e.evidence.map((p) => rows[p]).filter((r) => r && (r.state === "changed" || r.state === "new"));
  const changed = pending.some((r) => r.state === "changed");
  const empty = !e.bullets.some((b) => getT(b, ui.editLang));
  const has = e.evidence.length > 0;
  // The section's one action, always in the same place (like a Pull button): on while the AI has something
  // unread, greyed when there is nothing new. What changed is said once, on the folder's own row.
  const update = has && h("button", { class: "btn sm" + (pending.length ? " primary" : ""), id: "ev-update-" + e.id, "data-ai": "entry:" + e.id,
    disabled: !pending.length || !ui.chat.available,
    title: !ui.chat.available ? missingAgentText() : pending.length ? "" : t("Nothing new since the AI last read it"),
    onclick: () => aiEntry(empty && !changed ? "rewrite" : "sync", e.id, { lang: ui.editLang }) }, icon("sparkle"),
    pending.length && !changed ? (empty ? t("Let AI read the project and write bullets") : t("Let AI read it")) : t("Let AI update from the progress"));
  const more = has && h("button", { class: "btn icon sm ghost", title: t("More"), "aria-label": t("More"), onclick: (ev) => openMenu(ev.currentTarget, [
    { label: t("Check for updates"), icon: "refresh", onClick: () => checkEvidence(true).then(() => toast(t("Checked"))) },
    { label: t("Mark as in sync"), hint: t("the bullets already say it"), icon: "check", disabled: !pending.length, onClick: () => markSynced(e.id) },
  ], { align: "end" }) }, icon("more"));
  box.append(h("div", { class: "ev-head" },
    h("div", { class: "ev-head-text" }, h("span", { class: "ev-title" }, t("Project folders and evidence")),
      h("span", { class: "hint" }, t("The AI reads the code, README and commit history in them"))),
    update, more));
  const list = h("div", { class: "ev-list" });
  e.evidence.forEach((p, i) => list.append(evidenceRow(e, p, i, rows[p])));
  if (!has) list.append(h("div", { class: "ev-empty" }, t("No project linked yet. Choose a folder and the AI reads it when writing bullets; when the project changes later, this place and the library on the left will tell you.")));
  // one way to add: the folder (the usual case), with files or a typed path behind its arrow
  box.append(list, h("div", { class: "ev-actions" },
    h("div", { class: "ev-add" },
      h("button", { class: "btn sm", onclick: () => addEvidence(e, "folder") }, icon("plus"), t("Add project folder")),
      h("button", { class: "btn sm icon", title: t("More ways to add"), "aria-label": t("More ways to add"), onclick: (ev) => openMenu(ev.currentTarget, [
        { label: t("Add files"), icon: "file", onClick: () => addEvidence(e, "files") },
        { label: t("Type a path"), icon: "pen", onClick: () => typeEvidence(e) },
      ]) }, icon("chev")))));
  return box;
}

async function markSynced(id) {
  await saveDraft();
  try {
    const r = await api("POST", `/api/evidence/${encodeURIComponent(id)}/synced`);
    Object.assign(ui.evidence, r.status);
    paintEvidence();
    renderLibrary();
  } catch (err) { toast(err.message); }
}

// One check at a time; a request that arrives meanwhile (e.g. right after picking a folder)
// runs once the current one is done, so it always sees the latest data.
let evidenceBusy = null, evidenceAgain = null;
async function checkEvidence(force = false) {
  if (evidenceBusy) {
    evidenceAgain = evidenceAgain === null ? force : evidenceAgain || force;
    return evidenceBusy;
  }
  evidenceBusy = (async () => {
    try {
      const r = await api("GET", "/api/evidence" + (force ? "?force=1" : ""));
      const before = JSON.stringify(ui.evidence);
      ui.evidence = r.status;
      if (JSON.stringify(ui.evidence) !== before) { paintEvidence(); renderLibrary(); }
    } catch (_) { /* offline: keep the last known state */ }
    finally { evidenceBusy = null; }
    if (evidenceAgain !== null) { const f = evidenceAgain; evidenceAgain = null; await checkEvidence(f); }
  })();
  return evidenceBusy;
}

// refresh just the evidence block, so typing elsewhere in the form is not interrupted
function paintEvidence() {
  for (const card of document.querySelectorAll("#editor .doc-card")) {
    const ed = ui.eds.get(card.dataset.key);
    if (!ed || ed.kind !== "entry") continue;
    const old = card.querySelector(".evidence");
    if (old) old.replaceWith(evidenceEditor(ed.draft));
    const flag = card.querySelector(".ff-flag");
    if (flag) flag.replaceChildren(...[factFlag(ed.draft.id)].filter(Boolean));
  }
  markActive();
}

async function deleteEntry(id) {
  if (!(await modal({ title: t("Delete “{name}”?", { name: display((entryById(id) || {}).title) || entryLabel(entryById(id)) }), message: t("It is removed from the library and every subset. You can get it back from resume-studio-data/history if needed."), ok: t("Delete"), danger: true }))) return;
  const ed = ui.eds.get("entry:" + id);
  let s;
  try { s = await api("DELETE", "/api/entries/" + encodeURIComponent(id)); }
  catch (err) { toast(t("Could not be deleted: {error}", { error: err.message }), { warn: true }); return; }
  if (ed) { clearTimeout(ed.timer); ed.dirty = false; ed.failed = ""; }
  applyState(s);
  savedStatus();
  if (docMode()) syncDocument(); else select("profile");
  scheduleRender();
}

// the service hides it, not the page: two contacts with one label, or none, must be told apart (resume/model.py)
async function tickContact(subsetId, index, hide) {
  if (!(await saveDraft())) return;   // a label typed a moment ago is what it is hidden by; the corner says why it isn't saved
  const c = ((doc().profile || {}).contacts || [])[index];
  if (!c) return;
  try { applyState(await api("POST", `/api/subsets/${encodeURIComponent(subsetId)}/contact`, { index, label: c.label || "", hide })); }
  catch (e) { toast(t("Save failed: {error}", { error: e.message }), { warn: true }); if (e.status === 409) refresh(); return; }
  const ed = edFor("profile");
  if (stale(ed)) resetEd(ed);
  syncEditor();
  paintItem(ed);
  scheduleRender(200);
}

function profileForm(p = ui.draft) {
  p.contacts = p.contacts || [];
  // a contact written once serves every language; one already split by language (a phone number
  // per country) changes only in the language being edited
  const editT = (old, val) => isNeutral(old) ? val : { ...old, [ui.editLang]: val };
  const rows = h("div", { class: "list-rows contacts" });
  const v = subset();
  const job = v && v.id !== ALL;
  const hiddenC = new Set(job ? v.hide_contacts || [] : []);
  p.contacts.forEach((c, i) => {
    const shown = !(hiddenC.has(c.label || "") || c.id && hiddenC.has(c.id));
    rows.append(h("div", { class: "lr" + (job ? " job" : ""), "data-row": "contact:" + i },
      job && h("button", { class: "check c-check" + (shown ? " on" : ""), role: "checkbox", "aria-checked": String(shown),
        title: shown ? t("Hide in “{job}”", { job: subsetName(v) }) : t("Show in “{job}”", { job: subsetName(v) }),
        onclick: () => tickContact(v.id, i, shown) }),
      h("input", { class: "c-label", value: c.label ?? "", "aria-label": t("Contact {n}: label", { n: i + 1 }), placeholder: "email", spellcheck: "false", oninput: (ev) => { c.label = ev.target.value; touch(); } }),
      h("input", { class: "c-value", value: getT(c.value, ui.editLang), "aria-label": t("Contact {n}: text shown", { n: i + 1 }), placeholder: t("Text shown"), spellcheck: "false", oninput: (ev) => { c.value = editT(c.value, ev.target.value); touch(); } }),
      linkOpen(h("input", { class: "c-url", value: getT(c.url, ui.editLang), "aria-label": t("Contact {n}: link", { n: i + 1 }), placeholder: t("Link (optional) mailto: / https://"), spellcheck: "false", oninput: (ev) => { c.url = editT(c.url, ev.target.value); touch(); } })),
      h("button", { class: "btn icon sm ghost danger c-del", title: t("Delete"), onclick: () => { p.contacts.splice(i, 1); touch(); buildEditorKeepDraft(); } }, icon("x"))));
  });
  rows.append(h("button", { class: "btn sm", onclick: () => { p.contacts.push({ label: "", value: "", url: "" }); touch(); buildEditorKeepDraft(); } }, icon("plus"), t("Add contact")));
  return [
    h("div", { class: "ed-head" }, h("h2", null, t("Profile"))),
    card(t("Basics"), null, [
      tfield(t("Name"), p, "name", { i18n: true }),
      headlineField(v, job),
    ]),
    card(t("Contacts"), job ? t("Shown in order under the name; ticked = shown in “{job}”", { job: subsetName(v) }) : t("Shown in order under the name; switch to a subset to hide some of them"), rows),
    workCard(p),
    h("details", { class: "fact-fold", open: !ui.factClosed.has("profile") || null,
      ontoggle: (x) => { if (x.target.open) ui.factClosed.delete("profile"); else ui.factClosed.add("profile"); } },
    h("summary", null, icon("chevRight"), h("span", { class: "ff-t" }, t("Fact layer")), h("span", { class: "ff-sub" }, t("Only the AI sees this"))),
    h("div", { class: "card fact" }, h("div", { class: "card-b" }, tfield(t("Job search background, constraints, preferences"), p, "notes", { multiline: true, rows: 5 })))),
  ];
}

// Where the user may work (resume.yaml profile.work, jobhunt/natures.py): never on a resume. One record per country
// they look for work in (China: citizen; Australia: a 485 work visa from about 2027-07 to about 2029-07): adding a
// country is saying they look there, so no second list asks where (2026-11-14). The country and the visa are picked
// from lists, searchable as one types, never typed free where a list has them. A month only roughly known keeps a
// trailing "~" (EDTF), shown as "约".
const WORK_STATUSES = () => [
  { value: "citizen", label: t("Citizen") }, { value: "resident", label: t("Permanent resident") },
  { value: "work", label: t("Work visa") }, { value: "study", label: t("Student visa") }];
function workRights(w) {
  delete w.targets;   // where they looked for work, before a record per country said it (2026-11-14)
  if (Array.isArray(w.rights)) return w.rights;
  // the first shape (2026-11-13): a list of countries per status and one note, read as records
  const rights = [];
  for (const [k, s] of [["citizen", "citizen"], ["resident", "resident"], ["visa", "work"]]) {
    for (const cc of Array.isArray(w[k]) ? w[k] : []) rights.push({ country: cc, status: s });
    delete w[k];
  }
  const first = rights.find((r) => r.status === "work");
  if (first && w.note) first.visa = w.note;
  delete w.note;
  w.rights = rights;
  return rights;
}
function workCard(p) {
  const w = p.work = p.work && typeof p.work === "object" ? p.work : {};
  const rights = workRights(w);
  const list = h("div", { class: "wr-list" });
  let geo = { countries: [], visas: [] };
  const visaOptions = (r) => geo.visas.filter((v) => v.country === r.country && v.status === r.status)
    .map((v) => ({ value: v.name, label: v.name, desc: v.desc, find: v.find }));
  const paint = () => {
    list.replaceChildren(...rights.map((r, i) => {
      const visa = r.status === "work" || r.status === "study";
      // a visa picked from the list goes with its country and status; one typed by hand stays
      const dropListed = () => { if (r.visa && geo.visas.some((v) => v.name === r.visa) && !visaOptions(r).some((o) => o.value === r.visa)) delete r.visa; };
      const status = uiSelect({ cls: "wr-status", label: t("Status"), options: WORK_STATUSES(), value: r.status || "citizen",
        onChange: (v) => { r.status = v; if (v !== "work" && v !== "study") { delete r.visa; delete r.from; delete r.until; } else dropListed(); touch(); paint(); } });
      const used = new Set(rights.filter((x, j) => j !== i).map((x) => x.country));
      const country = uiSelect({ cls: "wr-country", label: t("Country"), value: r.country || "", search: true, placeholder: t("Pick a country"),
        searchPlaceholder: t("Search countries"),
        options: geo.countries.filter((c) => !used.has(c.code)).map((c) => ({ value: c.code, label: c.name, find: c.en + " " + c.code })),
        onChange: (v) => { r.country = v; dropListed(); touch(); paint(); } });
      const listed = visaOptions(r);
      const visaPick = visa && uiSelect({ cls: "wr-visa", label: t("Visa"), value: r.visa || "", search: true, create: true,
        placeholder: r.country ? t("Pick a visa") : t("Pick the country first"), searchPlaceholder: t("Search by name or subclass"),
        emptyText: listed.length ? t("Nothing matches; type its full name to use it") : t("No visa of this country is listed yet; type its full name"),
        options: listed, onChange: (v) => { if (String(v || "").trim()) r.visa = String(v).trim(); else delete r.visa; touch(); paint(); } });
      if (visaPick && !r.country) visaPick.disabled = true;
      // country and status on one line with its delete; a visa's name and its two dates below, each a line of its own
      return h("div", { class: "wr-row", "data-i": i, "data-status": r.status },
        h("div", { class: "wr-head" }, country.el, status.el,
          h("button", { type: "button", class: "btn icon sm ghost danger wr-del", title: t("Remove"), "aria-label": t("Remove"),
            onclick: () => { rights.splice(i, 1); touch(); paint(); } }, icon("x"))),
        visaPick && visaPick.el,
        visa && h("div", { class: "wr-dates" }, roughMonth(t("Valid from"), r, "from"), roughMonth(t("Valid until"), r, "until")));
    }));
  };
  paint();
  loadCountries().then((g) => { geo = g; paint(); });
  const add = h("button", { class: "btn sm wr-add", onclick: () => { rights.push({ country: "", status: rights.length ? "work" : "citizen" }); touch(); paint();
    const last = list.lastElementChild; if (last) last.querySelector(".wr-country").click(); } }, icon("plus"), t("Add a country"));
  return card(t("Where you can work"), t("The countries you look for work in. Never on a resume: the job search goes by it"), [
    h("div", { class: "field", "data-key": "work-rights" }, list, add),
  ]);
}
// a month that may be only roughly known: "2027-07", or "2027-07~" with 约 ticked
function roughMonth(label, r, key) {
  const btn = h("button", { type: "button", class: "select month-pick wr-month", "data-key": key, "aria-haspopup": "dialog", "aria-expanded": "false", "aria-label": label });
  const tick = h("button", { type: "button", class: "check-row wr-rough", role: "checkbox" });
  setTip(tick, t("Only roughly known, e.g. a visa not granted yet"));
  const paint = () => {
    const v = String(r[key] || ""), month = v.replace(/~$/, ""), rough = v.endsWith("~");
    btn.replaceChildren(icon("calendar"), h("span", { class: "sel-label" + (month ? "" : " ph") }, month ? shortDate(month) : t("Pick a month")), icon("chev"));
    tick.setAttribute("aria-checked", String(rough));
    tick.disabled = !month;
    tick.replaceChildren(h("span", { class: "check" + (rough ? " on" : "") }), t("Roughly"));
  };
  const set = (month, rough) => { if (month) r[key] = month + (rough ? "~" : ""); else delete r[key]; touch(); paint(); };
  btn.onclick = () => openMonthPicker(btn, label, String(r[key] || ""), (v) => set(v, String(r[key] || "").endsWith("~")));
  tick.onclick = () => { const v = String(r[key] || ""); if (v) set(v.replace(/~$/, ""), !v.endsWith("~")); };
  paint();
  return h("div", { class: "wr-when" }, h("span", { class: "wr-dl" }, label), h("div", { class: "wr-pick" }, btn, tick));
}

// the profile's "Where you can work", from a page that says what an employer asks of the user
async function openProfileWork() {
  if (W.ws !== "resume") setWorkspace("resume");
  await select("profile");
  const el = document.querySelector('#editor [data-key="work-rights"]');
  if (el) { el.scrollIntoView({ block: "center" }); const i = el.querySelector(".wr-country, .wr-add"); if (i) i.focus({ preventScroll: true }); }
}

// every country by ISO code (named in the interface's language, sorted as that language sorts) and the visas
// listed for them (jobhunt/visas.py), loaded once
let COUNTRIES = null;
async function loadCountries() {
  if (!COUNTRIES) COUNTRIES = api("GET", "/api/hunt/countries").then((r) => {
    const by = new Intl.Collator(document.documentElement.lang || undefined);
    return { countries: [...r.countries].sort((a, b) => by.compare(a.name, b.name)), visas: r.visas || [] };
  }).catch(() => { COUNTRIES = null; return { countries: [], visas: [] }; });
  return COUNTRIES;
}

// The headline under the name belongs to the resume picked at the top (ALL or a job), so it is
// edited right here, in that resume, instead of on a page of its own.
function headlineField(v, job) {
  let cur = (v && v.headline) || "";
  const typed = v && ui.heads.get(v.id);   // not in the file yet
  if (typed) for (const [l, x] of Object.entries(typed.texts)) cur = setT(cur, l, x);
  const multi = langs().length > 1;
  const neutral = multi && isNeutral(cur) && cur;
  const tag = multi ? h("span", { class: "lang-tag" + (neutral ? " neutral" : "") }, neutral ? t("Shared") : langShort(ui.editLang)) : null;
  return h("div", { class: "field" },
    h("label", null, t("Headline / job target"), tag, h("span", { class: "hint" }, t("Belongs to “{job}”; each subset has its own", { job: job ? subsetName(v) : "ALL" }))),
    h("input", { value: getT(cur, ui.editLang), "data-key": "headline", spellcheck: "false", "aria-label": t("Headline / job target"),
      placeholder: job ? t("e.g. AI Agent Engineer · LLM tooling & full-stack") : t("can be empty"),
      oninput: (ev) => queueHeadline(ui.editLang, ev.target.value) }));
}

// typed text waits half a second, each language's its own, and stays here until the file has it
function queueHeadline(lang, val) {
  const id = ui.subsetId;
  const x = ui.heads.get(id) || { id, texts: {}, timer: null, tries: 0, failed: "" };
  ui.heads.set(id, x);
  x.texts[lang] = val;
  setSaveStatus(t("Unsaved"));
  clearTimeout(x.timer);
  x.timer = setTimeout(() => saveHeadline(x), 500);
}
async function saveHeadline(x) {
  clearTimeout(x.timer);
  if (!subsets().some((v) => v.id === x.id) && x.id !== ALL) { ui.heads.delete(x.id); savedStatus(); return true; }   // its subset was deleted
  const sent = { ...x.texts };
  setSaveStatus(t("Saving…"));
  const ok = await mutateSubset((v) => { for (const [l, val] of Object.entries(sent)) v.headline = setT(v.headline, l, val); }, { id: x.id, quiet: true });
  if (ok) {
    for (const [l, val] of Object.entries(sent)) if (x.texts[l] === val) delete x.texts[l];
    x.failed = "";
    x.tries = 0;
    if (!Object.keys(x.texts).length && ui.heads.get(x.id) === x) ui.heads.delete(x.id);
  } else if (ui.heads.get(x.id) === x) {
    x.failed = ui.subsetError || t("Save failed");
    clearTimeout(x.timer);
    x.timer = setTimeout(() => saveHeadline(x), retryAfter(++x.tries));
  }
  savedStatus();
  return ok;
}

// Resume languages: any number, from the list the templates set well; the first is the default
// for new jobs. Removing one keeps its text in resume.yaml (adding it back brings the text back).
function resumeLangEditor(st, save) {
  const list = st.languages && st.languages.length ? [...st.languages] : ["en"];
  const commit = (next) => { st.languages = next; save(); };
  const rows = h("div", { class: "list-rows lang-rows" });
  list.forEach((code, i) => {
    rows.append(h("div", { class: "lr sort-row", style: "grid-template-columns: 26px 1fr auto 26px" },
      dragHandle((from, to) => commit(moved(list, from, to))),
      h("span", { class: "lang-name" }, langName(code), h("span", { class: "muted" }, ` · ${code}`)),
      i === 0 ? h("span", { class: "chip" }, t("Default")) : h("span"),
      h("button", { class: "btn icon sm ghost danger", disabled: list.length === 1, title: list.length === 1 ? t("A resume needs at least one language") : t("Remove (its text stays in resume.yaml)"),
        onclick: () => commit(list.filter((x) => x !== code)) }, icon("x"))));
  });
  const add = uiSelect({ cls: "field-select", label: t("Add a language"), placeholder: t("Add a language…"), menuWidth: 260,
    options: ((S && S.resume_langs) || []).filter((l) => !list.includes(l.code)).map((l) => ({ value: l.code, label: l.name, hint: l.code })),
    onChange: (code) => code && commit([...list, code]) });
  return h("div", null, rows, add.el);
}

async function putSettings(st) {
  try { applyState(await api("PUT", "/api/item", { kind: "settings", data: st, base: itemHash("settings") })); paintEditor({ keepScroll: true }); scheduleRender(); }
  catch (e) { toast(t("Save failed: {error}", { error: e.message })); }
}

// The "+" after the language buttons above the preview: where one looks first to add a language.
function openLangMenu(anchor) {
  const have = langs();
  const add = (code) => putSettings({ ...clone(doc().settings || {}), languages: [...have, code] });
  openMenu(anchor, [
    { label: t("Manage languages…"), icon: "settings", onClick: () => select("sections") },
    "sep",
    { header: t("Add a language") },
    ...((S && S.resume_langs) || []).filter((l) => !have.includes(l.code)).map((l) => ({ label: l.name, hint: l.code, onClick: () => add(l.code) })),
  ], { align: "end", focusFirst: true });
}

// App preferences belong to this computer (<skill>/.local/prefs.json), not to the resume, so they
// live behind the gear in the top bar (Ctrl+,) instead of on a resume page.
let closeSettings = () => {};
// a language picked in Settings waits for "Done" (Escape or a click outside drop it)
let pendingUiLang, uiLangSaved = false;
async function applyUiLang() {
  if (pendingUiLang !== undefined) {
    const code = pendingUiLang;
    if (code !== (I18N.chosen || null)) { await api("PUT", "/api/prefs", { ui_lang: code }); uiLangSaved = true; }
    pendingUiLang = undefined;
  }
  return uiLangSaved;   // saved but not shown yet: the page still has to reload
}
function openSettings(section = null) {
  const root = $("#modal-root");
  if (root.firstChild) return;
  pendingUiLang = undefined;
  const done = async () => {
    try { await applyAgentSetting(); await applyAiNewChat(); await applyJobsSettings(); await applyTracker(); await applyPlugins(); } catch (e) { toast(t("Save failed: {error}", { error: e.message })); return; }
    try { if (await applyUiLang()) { await saveDraft(); await ivFlushAll(); location.reload(); return; } }
    catch (e) { toast(t("Save failed: {error}", { error: e.message })); return; }
    close();
  };
  const close = () => {
    for (const k of Object.keys(jobsPending)) delete jobsPending[k];
    pendingTracker = undefined; pendingDaily = undefined; pendingPlugins = {};
    pendingUiLang = undefined; pendingAgentSetting = undefined; pendingAiNewChat = undefined; closeSettings = () => {}; root.replaceChildren(); document.removeEventListener("keydown", onKey); $("#settings-btn").focus(); };
  closeSettings = close;
  // bubble phase: an open dropdown takes Escape first (it stops the event in the capture phase)
  // a plugin's own page goes back to the list first, as its Back button does
  const onKey = (e) => { if (e.key !== "Escape") return; const sub = $(".settings-sub", root); if (sub && sub.back) sub.back(); else close(); };
  document.addEventListener("keydown", onKey);
  root.replaceChildren(h("div", { class: "modal-back", onmousedown: besideDialog(() => close()) },
    h("div", { class: "modal settings", role: "dialog", "aria-modal": "true", "aria-label": t("Settings") },
      // a plugin's own page takes the place of this list (web/plugins.js openPluginPage)
      h("div", { class: "settings-body" }, h("div", { class: "settings-main" },
      h("h3", null, t("Settings")),
      h("p", null, t("These belong to this computer, not to your resume.")),
      agentSettingsField(),
      aiNewChatField(),
      h("div", { class: "field" }, h("label", null, t("App language"), h("span", { class: "hint" }, t("The language of this window; it follows your computer unless you pick one"))), uiLangPicker()),
      h("div", { class: "field" }, h("label", null, t("Data file"), h("span", { class: "hint" }, t("Your resume is this file; companies, applications, the plan and chats are in the resume-studio-data folder next to it. The window opens it next time too"))),
        h("div", { class: "data-path" }, S.data_path),
        h("div", { class: "row wrap" },
          h("button", { class: "btn sm", onclick: () => api("POST", "/api/reveal", { path: S.data_path }) }, icon("external"), t("Show in the file manager")),
          h("button", { class: "btn sm", onclick: () => changeDataFile("open") }, icon("folderOpen"), t("Open another…")),
          h("button", { class: "btn sm", onclick: () => changeDataFile("new") }, icon("plus"), t("New…"))),
        h("div", { class: "row wrap" },
          h("button", { class: "btn sm", onclick: exportData }, icon("download"), t("Export all as a zip…")),
          h("button", { class: "btn sm", onclick: () => changeDataFile("move") }, icon("folder"), t("Move to another folder…")))),
      trackerField(),
      pluginsSettingsField())),
      h("div", { class: "acts" }, h("button", { class: "btn primary", onclick: done }, t("Done"))))));
  setTimeout(() => {
    if (section === "jobs") openPluginPage("career-ops");
    else $(".modal .select", root)?.focus();   // the dialog may be drawn anew or closed by then (a slow machine)
  }, 0);
}

// Work on another data file in this same window. Chats and history live next to each file, so
// they switch too; a reply Claude is still writing would be cut off, hence the question first.
async function changeDataFile(mode) {
  // the reload below would drop a language picked a moment ago in the same dialog
  try { await applyUiLang(); } catch (e) { toast(t("Save failed: {error}", { error: e.message })); return; }
  if (ui.chat.running) {
    closeSettings();
    if (!(await modal({ title: t("Switch data file?"), message: t("The AI is still working in the chat. Switching files stops it."), ok: t("Switch"), danger: true }))) return;
  }
  if (S) await saveDraft();
  await ivFlushAll();
  if (ivUnsaved()) { toast(IV.why); return; }   // still refused: moving on now would lose what is typed
  let r;
  try { r = await api("POST", "/api/data-file", { mode }); }
  catch (e) { toast(e.message, { ms: 6000 }); return; }
  if (!r.path || r.same) return;
  // what this window keeps for the file by its path goes along when the file moves
  if (r.moved) for (const k of ["plan-draft:", "iv-mock:"]) store(k + r.path, store(k + S.data_path));
  store("dataSwitched", r.moved ? (r.left.length ? "moved-left" : "moved") : r.created ? "new" : "open");
  location.reload();
}

// One zip of the data file, its resume-studio-data folder (without the cache) and the exported PDFs.
async function exportData() {
  await saveDraft();
  let r;
  try { r = await api("POST", "/api/data-export"); }
  catch (e) { toast(e.message); return; }
  if (r.path) toast(t("Exported {n} files to {path}", { n: r.files, path: r.path }), { ms: 6000 });
}

// The window's own language: the computer's unless the user picks one; "Done" reloads the page to apply it.
function uiLangPicker() {
  const sys = I18N.langs[I18N.system] || I18N.system;
  const sel = uiSelect({ cls: "field-select", label: t("App language"), menuWidth: 260, value: I18N.chosen || null,
    options: [{ value: null, label: t("Follow the computer ({lang})", { lang: sys }) },
      ...Object.entries(I18N.langs).map(([code, name]) => ({ value: code, label: name, hint: code }))],
    onChange: (code) => { pendingUiLang = code; } });
  return sel.el;
}

function sectionsForm() {
  if (!Array.isArray(ui.draft)) ui.draft = [];
  const list = ui.draft;
  const rows = h("div", { class: "list-rows section-rows" });
  // shown and moved in the order of the resume picked at the top (ALL or a job): the order belongs to it
  const ed = ui.ed;
  const now = (id) => (ed.renames || {})[id] ?? id;   // an id changed here a moment ago: the file still has the old one
  const ids = list.map((s) => s.id);
  // two sections with one id (a file edited by hand) both have a row, or one could be neither seen nor deleted
  const order = [...new Set([...((subset() || {}).sections || []).map(now), ...ids])].flatMap((id) => list.filter((s) => s.id === id));
  const change = async (fn) => { if (await saveDraft()) await mutateSubset(fn); buildEditorKeepDraft(); };   // a section just added or renamed goes first
  const move = (from, to) => change((v) => { v.sections = [...new Set(moved(order, from, to).map((s) => s.id))]; });
  const hidden = new Set(((subset() || {}).hide_sections || []).map(now));
  const where = isAll() ? "ALL" : subsetName(subset());
  const takeId = (s) => (id) => {
    if (list.some((x) => x !== s && x.id === id)) return t("ID {id} already exists", { id });
    if (!list.some((x) => x !== s && x.id === s.id)) {   // its entries and every subset follow (resume/service.py)
      const fits = sectionFits(s), first = Object.keys(ed.renames || {}).find((k) => ed.renames[k] === s.id) ?? s.id;
      ed.renames = { ...ed.renames, [first]: id };
      s.id = id;
      if (sectionFits(s) !== fits) s.fit = fits;   // the length range went by the old id
    } else s.id = id;
    touch(ed);
    saveItem(ed).then(() => { if (ui.ed === ed) buildEditorKeepDraft(); });
    return "";
  };
  order.forEach((s) => {
    const i = list.indexOf(s);
    const twice = list.some((x) => x !== s && x.id === s.id);
    const used = !twice && entries().some((e) => now(e.section) === s.id);
    const shown = !hidden.has(s.id);
    rows.append(h("div", { class: "lr sort-row" + (shown ? "" : " off"), "data-row": "section:" + s.id },
      dragHandle(move),
      h("button", { class: "check" + (shown ? " on" : ""), role: "checkbox", "aria-checked": String(shown),
        title: shown ? t("Hide in “{job}”", { job: where }) : t("Show in “{job}”", { job: where }),
        onclick: () => change((v) => {
          const set = new Set(v.hide_sections || []);
          if (shown) set.add(s.id); else set.delete(s.id);
          v.hide_sections = [...set];
          if (!v.hide_sections.length) delete v.hide_sections;
        }) }),
      wholeValue(h("input", { value: s.id, title: t("Section ID: a name for internal use, never printed. Its entries follow when it changes"), "aria-label": t("Section ID"), spellcheck: "false" }), () => s.id, takeId(s)),
      h("input", { value: getT(s.title, ui.editLang), "aria-label": t("Title shown"), placeholder: t("Title shown"), oninput: (ev) => { s.title = setT(s.title, ui.editLang, ev.target.value); touch(); } }),
      h("div", { class: "sec-kind" },
        uiSeg([{ value: "timeline", label: t("Timeline"), tip: t("Title + dates + bullets") }, { value: "list", label: t("List"), tip: t("“Category: items”, one per line, good for skills") }],
          s.kind || "timeline", (kind) => { s.kind = kind; touch(); buildEditorKeepDraft(); }, { cls: "sm", label: t("Section type") }),
        (s.kind || "timeline") === "timeline" && fitToggle(s)),
      h("button", { class: "btn icon sm ghost danger", disabled: used, title: used ? t("Some entries are still in this section") : t("Delete section"), onclick: () => { list.splice(i, 1); touch(); buildEditorKeepDraft(); } }, icon("x"))));
  });
  rows.append(h("button", { class: "btn sm", onclick: () => {
    const taken = new Set([...list.map((s) => s.id), ...entries().map((e) => e.section), ...Object.keys(ed.renames || {})]);
    let n = list.length + 1;
    while (taken.has(`section-${n}`)) n++;
    list.push({ id: `section-${n}`, title: t("New section"), kind: "timeline" }); touch(); buildEditorKeepDraft(); } }, icon("plus"), t("Add section")));

  const st = clone(doc().settings || {});
  const saveSettings = () => putSettings(st);
  const langEditor = resumeLangEditor(st, saveSettings);
  const roots = st.project_roots || [];
  const addRoot = async () => {
    let r;
    try { r = await api("POST", "/api/pick", { kind: "folder", initial: roots[0] || "" }); } catch (err) { toast(err.message); return; }
    const fresh = r.paths.filter((p) => !roots.includes(p));
    if (!fresh.length) return;
    st.project_roots = [...roots, ...fresh];
    saveSettings();
  };
  const rootRows = h("div", { class: "ev-list" }, roots.map((p, i) => h("div", { class: "ev-row same" },
    h("span", { class: "ev-ic" }, icon("folder")),
    h("div", { class: "ev-main" }, h("div", { class: "ev-name" }, h("b", null, p.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p)), h("div", { class: "ev-path" }, p)),
    h("div", { class: "ev-tools", style: "opacity:1" },
      h("button", { class: "btn icon sm ghost", title: t("Show in the file manager"), onclick: () => api("POST", "/api/reveal-any", { path: p }) }, icon("external")),
      h("button", { class: "btn icon sm ghost danger", title: t("Remove (doesn't delete any files)"), onclick: () => { st.project_roots = roots.filter((_, j) => j !== i); if (!st.project_roots.length) delete st.project_roots; saveSettings(); } }, icon("x"))))));
  return [
    h("div", { class: "ed-head" }, h("h1", null, t("Sections & resume settings")), h("span", { class: "spacer" }), langSwitch()),
    card(t("Sections"), t("Order and ticks belong to “{job}”; new subsets start from ALL's order", { job: isAll() ? "ALL" : subsetName(subset()) }), [
      h("p", { class: "muted", style: "margin:0 0 10px;font-size:var(--fs-meta)" }, t("Timeline = title + dates + bullets; List = “Category: items”, one per line, good for skills.")), rows]),
    card(t("Resume settings"), t("Saved in resume.yaml"), [
      h("div", { class: "field" }, h("label", null, t("Resume languages"), h("span", { class: "hint" }, t("Each language keeps its own text; the first one is the default for new subsets"))), langEditor),
      h("div", { class: "field" }, h("label", null, t("Export folder"), h("span", { class: "hint" }, t("relative to resume.yaml, or a full path"))),
        h("input", { value: st.export_dir || "exports", spellcheck: "false", "aria-label": t("Export folder"), onchange: (ev) => { st.export_dir = ev.target.value.trim() || "exports"; saveSettings(); } })),
    ]),
    card(t("My project folders"), t("Where your own projects live, e.g. D:/Projects"), [
      h("p", { class: "muted", style: "margin:0 0 10px;font-size:var(--fs-meta)" }, t("The AI will know your projects are here: ask it in the chat which ones are worth a place on your resume; picking a folder for an entry also starts here.")),
      rootRows,
      h("div", { class: "ev-actions" }, h("button", { class: "btn sm", onclick: addRoot }, icon("folder"), t("Choose folder")),
        roots.length && ui.chat.available ? h("button", { class: "btn sm ghost", "data-ai": "pick-projects", onclick: () => aiRun("pick-projects", () => sendChat(t("Look at my project folders ({folders}) and pick the projects most worth putting on my resume, with your reasons. Don't change resume.yaml yet; once I confirm, add them one at a time.", { folders: roots.join(", ") }), { fresh: true, title: t("Pick projects for my resume") })) }, icon("sparkle"), t("Let AI pick projects")) : null),
    ]),
  ];
}

// A job's own name, ID and headline. Which entries: ticks in the library; section order and
// visibility: Sections & resume settings; template, language, layout: above the preview.
function subsetForm() {
  const v = ui.draft, ed = ui.ed;
  const idBox = wholeValue(h("input", { value: v.id, "data-key": "id", "aria-label": "ID", spellcheck: "false" }), () => v.id, (id) => {
    if (subsets().some((x) => x.id !== ed.id && x.id.toLowerCase() === id.toLowerCase())) return t("ID {id} already exists", { id });
    v.id = id;
    touch(ed);
    saveItem(ed);
    return "";
  });
  return [
    h("div", { class: "ed-head" }, h("h1", null, t("Subset settings")), h("span", { class: "id" }, v.id), h("span", { class: "spacer" }), langSwitch()),
    postingLink(v),
    card(t("Subset"), t("Tick entries in the library on the left; template, language and layout are above the preview"), [
      h("div", { class: "grid2" }, tfield(t("Name"), v, "label", { placeholder: t("AI Agent Engineer") }), h("div", { class: "field" }, h("label", null, "ID", h("span", { class: "hint" }, t("also the export file name"))), idBox)),
      tfield(t("Headline / job target"), v, "headline", { i18n: true, placeholder: t("e.g. AI Agent Engineer · LLM tooling & full-stack") }),
    ]),
  ];
}

// ================================================================ a subset's versions (kept like commits)
// A version freezes what the subset says, shared entries included; the window never makes one by
// itself except right before going back to an older one, so that step can be undone too.
const VS = {
  for: null, list: null, loading: false,   // GET /api/subsets/<for>/versions
  open: null,                              // "n>m" whose changes are shown (m = "now" for the current text); "row " before it: under a version's own row
  compare: {},                             // "n>m" -> {items} | {error}
  viewing: null,                           // {subset, n}: the preview shows that version instead of now
};
// a kept version is what the preview shows: one of the resume picked, or of a deleted subset (its own page is all it has)
const viewingKept = () => !!VS.viewing && (VS.viewing.subset === ui.subsetId || !subsets().some((v) => v.id === VS.viewing.subset));
const versionStatus = (id = ui.subsetId) => (S && S.subset_versions && S.subset_versions[id]) || null;
// a version's number as shown (v2, v2.1: resume/versions.py `names`); `n` is its running number, kept by applications
// Versions are kept and numbered by themselves when the subset goes out (resume/versions.py `names`): the user
// never keeps or numbers one. v2.3: the third wording sent while the entries and sections stayed as in v2.
const vName = (id, n) => (n == null ? "" : ((versionStatus(id) || {}).names || {})[n]
  || (VS.for === id && VS.list && ((VS.list.versions || []).find((x) => x.n === n) || {}).name) || "");
const vNext = (id = ui.subsetId) => (versionStatus(id) || {}).next || "1.1";
const versionsUrl = (id, rest = "") => `/api/subsets/${encodeURIComponent(id)}/versions${rest}`;
const fmtWhen = (at) => { const d = new Date(at); return isNaN(d) ? at || "" : d.toLocaleString(LOCALE, { dateStyle: "medium", timeStyle: "short" }); };

function renderVersionChip() {
  const b = $("#subset-version");
  const v = subset();
  const st = versionStatus();
  if (!b) return;
  b.classList.toggle("hidden", !v || isAll() || !st);
  if (!v || isAll() || !st) return;
  const id = ui.subsetId;
  b.className = "vchip" + (st.last_sent ? "" : " none");
  const label = !st.last_sent ? t("Not sent yet")
    : st.sent_same ? `v${vName(id, st.sent_same)}` : t("v{n} · not sent yet", { n: st.next });
  b.replaceChildren(icon("history"), h("span", null, label));
  // the tip leads with the label: a narrow window shows the chip as its icon alone (style.css)
  b.setAttribute("aria-label", label);
  setTip(b, label + " · " + (!st.last_sent ? t("Each time this resume is sent, what it says is kept and numbered by itself")
    : st.sent_same ? t("What roles got when it went out as v{n}", { n: vName(id, st.sent_same) })
    : t("Changed since v{n} went out; when it is next sent it is kept as v{m} by itself", { n: vName(id, st.last_sent), m: st.next })));
  b.onclick = () => select("versions", id);
  // the history is open and a send kept a version (the data file didn't change, so nothing else repaints it)
  if (ui.sel.kind === "versions" && ui.sel.id === id && VS.for === id && VS.list && VS.list.status && !VS.loading
      && JSON.stringify(st) !== JSON.stringify(VS.list.status)) loadVersions(id, { quiet: true });
}

async function loadVersions(id, { quiet = false } = {}) {
  if (VS.loading && VS.for === id) return;
  if (VS.for !== id) { VS.for = id; VS.list = null; VS.open = null; VS.compare = {}; }
  VS.loading = true;
  VS.digest = S && S.digest;   // the file state it was read against (one re-read per change, never a loop)
  try { VS.list = await api("GET", versionsUrl(id)); }
  catch (e) { VS.list = { error: e.message, versions: [] }; }
  finally { VS.loading = false; }
  if (ui.sel.kind === "versions" && ui.sel.id === id) paintEditor({ keepScroll: true, flash: !quiet && false });
}

const vLabel = (x) => (x.name ? "v" + x.name : t("Saved copy"));

async function editVersionNote(v) {
  const note = await modal({ title: t("Note for {version}", { version: vLabel(v) }), optional: true, input: v.note || "", ok: t("Save"),
    placeholder: t("A note, e.g. sent with the autumn applications") });
  if (note === null) return;
  try { VS.list = await api("PUT", versionsUrl(VS.for, "/" + v.n), { note }); paintEditor({ keepScroll: true }); }
  catch (e) { toast(e.message); }
}

// the changes from version a to b (b = "now": the subset as it is), shown like `git show`
async function toggleChanges(a, b, where = "") {
  const key = `${a}>${b}`, at = where + key;
  VS.open = VS.open === at ? null : at;
  paintEditor({ keepScroll: true });
  if (VS.open !== at || VS.compare[key]) return;
  try { VS.compare[key] = await api("GET", versionsUrl(VS.for, `/${a}/compare` + (b === "now" ? "" : `?to=${b}`))); }
  catch (e) { VS.compare[key] = { error: e.message }; }
  if (VS.open === at) paintEditor({ keepScroll: true });
}

const CHANGE_NAMES = { added: "Added", removed: "Removed", changed: "Changed" };
function changesEl(key) {
  const r = VS.compare[key];
  if (!r) return h("p", { class: "muted vdiff-empty" }, t("Comparing…"));
  if (r.error) return h("p", { class: "muted vdiff-empty" }, r.error);
  if (!r.items.length) return h("p", { class: "muted vdiff-empty" }, t("No differences"));
  return h("div", { class: "vdiff" }, r.items.map((it) => h("div", { class: "vd-item" },
    h("div", { class: "vd-head" }, h("span", { class: "vd-name" }, it.name), h("span", { class: "chip vd-" + it.status }, t(CHANGE_NAMES[it.status]))),
    diffEl(it.before, it.after, `${key}:${it.kind}:${it.id}`))));
}

function versionsView() {
  const id = ui.sel.id;
  const v = subsets().find((x) => x.id === id) || null;
  const head = h("div", { class: "ed-head" }, h("h1", null, t("Versions")), h("span", { class: "id" }, v ? subsetName(v) : id));
  if (VS.for !== id || !VS.list) { loadVersions(id, { quiet: true }); return [head, h("p", { class: "muted" }, t("Loading…"))]; }
  if (VS.list.status && v && VS.digest !== S.digest && JSON.stringify(versionStatus(id)) !== JSON.stringify(VS.list.status)) {   // the text changed since it was read
    for (const k of Object.keys(VS.compare)) if (k.endsWith(">now")) delete VS.compare[k];
    setTimeout(() => loadVersions(id, { quiet: true }), 0);
  }
  const L = VS.list;
  if (L.error) return [head, h("p", { class: "muted" }, L.error)];
  const st = L.status;
  const out = [head];
  if (st) {
    // nothing to keep or number here: a send does both (resume/versions.py); this says where the resume stands
    const last = st.last_sent;
    const nowKey = last ? `${last}>now` : null;
    out.push(card(t("Now"), !last ? t("Not sent yet") : st.sent_same ? t("Same as v{n}", { n: vName(id, st.sent_same) }) : t("Changed since v{n}", { n: vName(id, last) }), [
      h("p", { class: "card-p vnow" }, !last ? t("When it is first sent, it is kept as v{n}.", { n: st.next })
        : st.sent_same ? t("Sent as it is now: a role that gets it next gets v{n} again.", { n: vName(id, st.sent_same) })
        : t("When it is next sent, it is kept as v{n}.", { n: st.next })),
      h("p", { class: "card-p muted" }, t("Each time this resume is sent, what it says is kept and numbered by itself: the first number moves when its entries or the order of its sections change, the second counts the different wordings sent since.")),
      nowKey && !st.sent_same && h("button", { class: "btn sm ghost vshow" + (VS.open === nowKey ? " on" : ""), "aria-expanded": String(VS.open === nowKey), onclick: () => toggleChanges(last, "now") },
        icon(VS.open === nowKey ? "down" : "chevRight"), t("What changed since v{n}", { n: vName(id, last) })),
      nowKey && VS.open === nowKey && changesEl(nowKey),
    ]));
  } else {
    out.push(h("div", { class: "banner info" }, icon("alert"), h("span", null, t("This subset was deleted. Its versions stay: preview, export, or go back to one to bring the subset back."))));
  }
  const rows = L.versions.map((x) => {
    // the one kept before it: the numbers may leave gaps
    const before = Math.max(0, ...L.versions.map((y) => y.n).filter((n) => n < x.n));
    const key = `${before}>${x.n}`;
    const open = VS.open === key;
    const toNow = VS.open === `row ${x.n}>now`;
    const viewing = VS.viewing && VS.viewing.subset === id && VS.viewing.n === x.n;
    const went = sentWith(id, x.n) || [];
    return h("div", { class: "vrow" + (open ? " open" : "") + (viewing ? " viewing" : ""), "data-n": x.n },
      h("div", { class: "vline" },
        h("button", { class: "vtoggle", "aria-expanded": String(open), title: before ? t("What changed from the one kept before") : t("What it holds"),
          onclick: () => toggleChanges(before, x.n) }, icon(open ? "down" : "chevRight"), h("span", { class: "vnum" + (x.name ? "" : " copy") }, vLabel(x))),
        h("div", { class: "vmain" },
          h("div", { class: "vtext" + (x.note ? "" : " muted") }, x.note || (x.auto ? t("Kept by itself before going back; never sent") : t("No note"))),
          h("div", { class: "vmeta" }, fmtWhen(x.sent_at || x.at), st && st.same_as === x.n ? " · " + t("same as now") : "")),
        h("span", { class: "vacts" },   // the row's two buttons stay together when the line is too narrow for them
          h("button", { class: "btn sm" + (viewing ? " on" : ""), onclick: () => (viewing ? stopViewing() : viewVersion(id, x.n)) }, icon("file"), viewing ? t("Back to now") : t("Preview")),
          h("button", { class: "btn icon sm ghost", title: t("More"), "aria-label": t("More"), "aria-haspopup": "menu", onclick: (e) => versionRowMenu(e.currentTarget, x) }, icon("more")))),
      went.length > 0 && h("div", { class: "vsent" }, h("span", { class: "vsent-label" }, t("Went to {n} role", { n: went.length }, "Went to {n} roles")),
        went.map((w) => sentRoleChip(w.a))),
      open && changesEl(key),
      toNow && [h("div", { class: "vsent to-now" }, h("span", { class: "vsent-label" }, x.name ? t("What changed since v{n}", { n: x.name }) : t("Compare with now"))), changesEl(`${x.n}>now`)]);
  });
  out.push(card(t("History"), L.versions.length ? t("{n} version", { n: L.versions.length }, "{n} versions") : "",
    rows.length ? rows : h("p", { class: "muted card-p" }, t("Nothing sent yet. Mark it sent on a role or a careers site, and the version it went out as appears here."))));
  return out;
}

function versionRowMenu(anchor, x) {
  const st = (VS.list && VS.list.status) || null;
  openMenu(anchor, [
    st && { label: t("Compare with now"), icon: "git", onClick: () => toggleChanges(x.n, "now", "row ") },
    { label: t("Export PDF"), hint: `${VS.for}-${x.name ? "v" + x.name : "copy-" + x.n}.pdf`, icon: "file", onClick: () => exportVersion(VS.for, x.n) },
    { label: t("Edit note"), icon: "pen", onClick: () => editVersionNote(x) },
    "sep",
    { label: st ? t("Go back to {version}…", { version: vLabel(x) }) : t("Bring the subset back as {version}…", { version: vLabel(x) }), icon: "undo", onClick: () => restoreVersion(x.n) },
  ], { minWidth: 240 });
}

async function viewVersion(id, n) {
  VS.viewing = { subset: id, n };
  if (ui.sel.kind === "versions") paintEditor({ keepScroll: true });
  paintViewing();
  clearPages();
  setBadge({ busy: true });
  try {
    const res = await api("POST", versionsUrl(id, `/${n}/render`));
    if (!VS.viewing || VS.viewing.n !== n || VS.viewing.subset !== id) return;
    await showPages(res);
    setBadge(res);
  } catch (e) { setBadge({ ok: false, errors: [e.message] }); }
}

function stopViewing() {
  if (!VS.viewing) return;
  VS.viewing = null;
  paintViewing();
  if (ui.sel.kind === "versions") paintEditor({ keepScroll: true });
  clearPages();
  scheduleRender(0);
}

function paintViewing() {
  const box = $("#viewing");
  const on = VS.viewing && VS.viewing.subset === ui.subsetId;
  box.classList.toggle("hidden", !on);
  renderIssues();
  if (!on) { box.replaceChildren(); return; }
  const vx = vName(VS.viewing.subset, VS.viewing.n);
  box.replaceChildren(icon("history"), h("span", { class: "vw-text" }, t("Previewing {version}, as it was kept. Edits you make now don't show here.", { version: vx ? "v" + vx : t("the copy") })),
    h("button", { class: "btn sm", onclick: stopViewing }, t("Back to now")));
}

async function exportVersion(id, n) {
  try {
    const r = await api("POST", versionsUrl(id, `/${n}/export`));
    if (!r.ok) { toast(t("Export failed; see the error above the preview")); setBadge(r); return; }
    const file = r.exported.pdf.split(/[\\/]/).pop();
    toast(t("Exported {file}", { file }), { ms: 6000, action: { label: t("Open folder"), fn: () => api("POST", "/api/reveal", { path: r.exported.pdf }) } });
  } catch (e) { toast(t("Export failed: {error}", { error: e.message })); }
}

async function restoreVersion(n) {
  const id = VS.for;
  let imp;
  try { imp = await api("GET", versionsUrl(id, `/${n}/restore`)); } catch (e) { toast(e.message); return; }
  const st = VS.list && VS.list.status;
  const name = subsetName(subsets().find((x) => x.id === id)) || id;
  const label = (k) => (vName(id, k) ? "v" + vName(id, k) : t("the copy"));
  const nn = label(n);
  const list = (xs) => xs.map((x) => t("“{name}”", { name: x })).join(t(", "));
  const lines = [!st ? t("“{name}” comes back as it was in {version}.", { name, version: nn })
    : st.same_as ? t("What “{name}” says now is kept as {version}, so you can come back to it.", { name, version: label(st.same_as) })
    : t("What “{name}” says now is kept as a copy first, so you can come back to it.", { name })];
  if (imp.entries.length) lines.push(t("These library entries go back to their wording then: {list}.", { list: list(imp.entries) }));
  if (imp.others.length) lines.push(t("Other subsets that use them change too: {list}.", { list: list(imp.others) }));
  if (imp.back.length) lines.push(t("Deleted since, and put back into the library: {list}.", { list: list(imp.back) }));
  if (imp.profile) lines.push(t("Your name and contacts go back too, and every subset shows them."));
  if (imp.sections) lines.push(t("Section titles go back too."));
  const ok = await modal({ title: t("Go back to {version}?", { version: nn }), message: h("div", { class: "modal-lines" }, lines.map((l) => h("p", null, l))),
    ok: t("Go back to it"), danger: imp.others.length > 0 || imp.profile });
  if (!ok) return;
  await saveDraft();
  try {
    const s = await api("POST", versionsUrl(id, `/${n}/restore`));
    VS.viewing = null; VS.compare = {}; VS.open = null;
    applyState(s);
    if (ui.subsetId !== id && subsets().some((x) => x.id === id)) await switchSubset(id);
    paintViewing();
    await loadVersions(id, { quiet: true });
    const kept = VS.list && VS.list.versions[0];
    toast(kept && kept.auto && kept.n !== n ? t("Back to {version}; what it said before is kept as a copy", { version: nn }) : t("Back to {version}", { version: nn }));
    clearPages();
    scheduleRender(0);
  } catch (e) { toast(t("Couldn't go back: {error}", { error: e.message })); }
}

// ================================================================ AI polish (runs in the chat)
const AI_LABELS = { mock: "Mock interview", probe: "Follow-up", answer: "Answer", iv_predict: "Predict the questions", iv_probe: "Follow-up", iv_answer: "Answer", iv_mock: "Mock interview", iv_review: "Review", polish: "Polish", rewrite: "Rewrite in every language", skills: "Skill levels: read the fact layer", translate: "Another language", fit: "Adjust bullet length", sync: "Update from the project", batch_translate: "Fill in a language", batch_fit: "Adjust bullet length", batch_sync: "Update from the project",
  autofill_read: "Read a profile", autofill_apply: "Update a profile" };

// Compare individual values instead of treating an entire field as a replacement.
function aiChanges(before, after) {
  const changes = [];
  const equal = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  const label = (path) => path.join(" · ");
  const walk = (a, b, path) => {
    if (equal(a, b)) return;
    if (Array.isArray(a) || Array.isArray(b)) {
      const old = Array.isArray(a) ? a : [], next = Array.isArray(b) ? b : [];
      // Preserve exact matches as anchors, then pair remaining items only when their text is similar.
      const ops = lcsOps(old.map(JSON.stringify), next.map(JSON.stringify));
      let oi = 0, ni = 0, pendingOld = [], pendingNew = [];
      // LCS leaves moved values as one deletion and one insertion. Match identical
      // unmatched values across blocks before pairing edited items.
      let scanOld = 0, scanNew = 0;
      const removed = [], added = [];
      for (const [op] of ops) {
        if (op === "same") { scanOld++; scanNew++; }
        else if (op === "del") removed.push(scanOld++);
        else added.push(scanNew++);
      }
      const movedOld = new Set(), movedNew = new Set();
      for (const x of removed) {
        const y = added.find((n) => !movedNew.has(n) && equal(old[x], next[n]));
        if (y !== undefined) {
          movedOld.add(x); movedNew.add(y);
          changes.push({ path: label(path), move: true, from: x + 1, to: y + 1, value: old[x] });
        }
      }
      const flush = () => {
        while (pendingOld.length && pendingNew.length) {
          const x = pendingOld[0], y = pendingNew[0];
          const text = (v) => typeof v === "string" ? v : JSON.stringify(v ?? "");
          const aa = text(x.value), bb = text(y.value);
          if (wordMarks(aa, bb)) { walk(x.value, y.value, [...path, `${x.index + 1}`]); pendingOld.shift(); pendingNew.shift(); }
          else break;
        }
        for (const x of pendingOld) walk(x.value, undefined, [...path, `${x.index + 1}`]);
        for (const x of pendingNew) walk(undefined, x.value, [...path, `${x.index + 1}`]);
        pendingOld = []; pendingNew = [];
      };
      for (const [op] of ops) {
        if (op === "same") { flush(); oi++; ni++; }
        else if (op === "del") { if (!movedOld.has(oi)) pendingOld.push({ value: old[oi], index: oi }); oi++; }
        else { if (!movedNew.has(ni)) pendingNew.push({ value: next[ni], index: ni }); ni++; }
      }
      flush(); return;
    }
    const object = (v) => v && typeof v === "object" && !Array.isArray(v);
    if (object(a) || object(b)) {
      const keys = [...new Set([...Object.keys(a || {}), ...Object.keys(b || {})])];
      keys.sort((x, y) => (x === ui.editLang ? -1 : y === ui.editLang ? 1 : 0));
      for (const k of keys) {
        const field = { q: t("Question"), a: t("Answer"), follow_ups: t("Follow-up") }[k] || (k === "zh" ? "中文" : k === "en" ? "English" : k);
        walk(object(a) ? a[k] : undefined, object(b) ? b[k] : undefined, [...path, field]);
      }
      return;
    }
    changes.push({ path: label(path), before: a, after: b });
  };
  const names = { title: t("Name"), subtitle: t("Subtitle"), bullets: t("Bullets"), tech: t("Tech"), location: t("Location"), start: t("Start"), end: t("End"), date: t("Date"), link: t("Link"), notes: t("Fact layer"), evidence: t("Evidence paths"), interview: t("Mock interview") };
  for (const k of new Set([...Object.keys(before), ...Object.keys(after)])) {
    if (k !== "id") walk(before[k], after[k], [names[k] || k]);
  }
  return changes;
}

function aiDiff(id) {
  const a = ui.ai[id], before = a.snapshot, after = a.result || entryById(id) || {};
  const changes = aiChanges(before, after);
  const show = (v) => v === undefined || v === null ? "" : v === "" ? t("(hidden)") : String(v);
  const clean = (v) => show(v).replace(/\*\*(.*?)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1");
  // every change is a path and a diff: − the old line, + the new one, the words that differ marked (like `git diff --word-diff`)
  const rows = changes.map((c, x) => {
    if (c.move) {
      const value = c.value && typeof c.value === "object" ? (c.value[ui.editLang] || Object.values(c.value).find((v) => typeof v === "string") || JSON.stringify(c.value)) : c.value;
      return h("div", { class: "ai-change" }, h("div", { class: "ai-change-path" }, c.path, h("span", { class: "ai-change-move" }, t("Moved: position {from} → {to}", { from: c.from, to: c.to }))),
        h("div", { class: "diff" }, h("div", { class: "dl dl-same" }, h("span", { class: "dl-sign", "aria-hidden": "true" }, "↕"), h("span", { class: "dl-text" }, clean(value)))));
    }
    const old = clean(c.before), next = clean(c.after);
    // formatting-only edits (bold, code marks) stay visible rather than showing as no change
    const same = old === next && !Object.is(c.before, c.after);
    return h("div", { class: "ai-change" }, h("div", { class: "ai-change-path" }, c.path),
      diffEl(same ? show(c.before) : old, same ? show(c.after) : next, `ai:${id}:${x}`));
  });
  const close = () => keepAi(id);
  return card(changes.length ? t("The AI changed this entry") : t("The AI didn't change this entry"), `${a.action in AI_LABELS ? t(AI_LABELS[a.action]) : ""} · ${t("the chat explains why")}`, [
    changes.length > 0 && h("p", { class: "ai-review-summary" }, t("{n} changed item", { n: changes.length }, "{n} changed items")),
    h("div", { class: "ai-changes" }, rows),
    h("div", { class: "row", style: "margin-top:12px" },
      // keeping is the expected answer; undo is the safe way back, not a destructive one
      h("button", { class: "btn sm primary", onclick: close }, icon("check"), changes.length ? t("Keep") : t("Got it")),
      changes.length > 0 && h("button", { class: "btn sm", onclick: () => undoAi(id) }, icon("undo"), t("Undo, back to before")),
      h("button", { class: "btn sm ghost", onclick: () => showChat() }, icon("chat"), t("Open the chat"))),
  ], { cls: "diff ai-review" });   // diff: sits flush in its doc card (style.css)
}

// Keep what the AI wrote: the review card goes, the words stay
function keepAi(id) {
  if (!ui.ai[id]) return;
  delete ui.ai[id];
  paintItem(edFor("entry", id));
  renderChat();
}

// lines taken out and put in by the AI in one entry, counted like `git diff --stat`
function aiStat(id) {
  const a = ui.ai[id];
  let add = 0, del = 0;
  for (const c of aiChanges(a.snapshot, a.result || entryById(id) || {})) {
    if (c.move) { add++; del++; continue; }
    const str = (v) => (v === undefined || v === null ? "" : String(v));
    for (const r of diffRows(str(c.before), str(c.after))) { if (r.kind === "add") add++; else if (r.kind === "del") del++; }
  }
  return { add, del };
}

// the entries this chat's AI changed and the user hasn't kept or undone yet, in the library's order
function pendingReview(chatId) {
  const order = new Map(entries().map((e, i) => [e.id, i]));
  return Object.entries(ui.ai).filter(([, a]) => a.chat === chatId && a.done && a.result).map(([id]) => id)
    .sort((x, y) => (order.get(x) ?? 1e9) - (order.get(y) ?? 1e9));
}

// open an entry's review card: the resume workspace, the entry, its diff in view
async function showAiReview(id) {
  if (W.ws !== "resume") setWorkspace("resume");
  await select("entry", id);
  const card = document.querySelector(`#editor .doc-card[data-key="entry:${CSS.escape(id)}"] .ai-review`);
  if (card) card.scrollIntoView({ block: "start", behavior: "smooth" });
}

// Under the last reply, like an editor's "review changes" list: each changed entry with +/− lines, a click
// opens its diff, and each can be kept or undone without going there (2026-11-15).
function aiReviewEl(chatId) {
  const ids = pendingReview(chatId);
  if (!ids.length) return null;
  const stats = Object.fromEntries(ids.map((id) => [id, aiStat(id)]));
  const rows = ids.map((id) => {
    const e = entryById(id), st = stats[id];
    const name = e ? display(e.title) || entryLabel(e) : id;
    return h("div", { class: "rv-row", "data-id": id },
      h("button", { type: "button", class: "rv-name", title: t("Show what changed in “{name}”", { name }), onclick: () => showAiReview(id) },
        icon("file"), h("span", { class: "rv-title" }, name)),
      h("span", { class: "rv-stat", title: t("{add} line(s) added, {del} removed", { add: st.add, del: st.del }) },
        h("span", { class: "rv-add" }, "+" + st.add), h("span", { class: "rv-del" }, "−" + st.del)),
      h("button", { type: "button", class: "btn icon sm ghost", title: t("Undo, back to before"), "aria-label": t("Undo the changes to “{name}”", { name }), onclick: () => undoAi(id) }, icon("undo")),
      h("button", { type: "button", class: "btn icon sm ghost rv-keep", title: t("Keep"), "aria-label": t("Keep the changes to “{name}”", { name }), onclick: () => keepAi(id) }, icon("check")));
  });
  // one unit for the chat's redraws (chat.js patchNode): the same list stays as it is, so a click never lands on a
  // button that a redraw is swapping out
  const sig = ids.map((id) => `${id}:${stats[id].add}:${stats[id].del}:${display((entryById(id) || {}).title)}`).join("|");
  return h("div", { class: "rv-box", "data-review": sig },
    h("div", { class: "rv-head" },
      h("span", { class: "rv-count" }, t("{n} entry changed", { n: ids.length }, "{n} entries changed")),
      h("span", { class: "spacer" }),
      ids.length > 1 && h("button", { type: "button", class: "btn sm ghost", onclick: () => undoAllAi(ids) }, t("Undo all")),
      h("button", { type: "button", class: "btn sm primary", onclick: () => { for (const id of ids) keepAi(id); } }, icon("check"), ids.length > 1 ? t("Keep all") : t("Keep"))),
    rows);
}

async function undoAllAi(ids) {
  for (const id of ids) await undoAi(id, { quiet: true });
  renderChat();
  toast(t("Restored to before the change"));
}

// the actions after which the project counts as read (resume/api.py `synced`)
const SYNCING = new Set(["sync", "polish", "rewrite", "batch_sync"]);
async function undoAi(id, { quiet = false } = {}) {
  const a = ui.ai[id], current = entryById(id), result = a.result;
  if (!current || !result) return;
  const ed = ui.eds.get("entry:" + id);
  if (ed && ed.dirty) { toast(t("Save your edits before undoing the AI changes.")); return; }
  const keys = [...new Set([...Object.keys(a.snapshot), ...Object.keys(result)])].filter((k) => k !== "id" && JSON.stringify(a.snapshot[k]) !== JSON.stringify(result[k]));
  if (keys.some((k) => JSON.stringify(current[k]) !== JSON.stringify(result[k]))) {
    toast(t("This entry changed again after the AI finished. Undo was not applied; review the current entry first."));
    return;
  }
  const restored = clone(current);
  for (const k of keys) { if (k in a.snapshot) restored[k] = clone(a.snapshot[k]); else delete restored[k]; }
  try {
    const s = await api("PUT", "/api/item", { kind: "entry", id, data: restored, base: itemHash("entry", id) });
    delete ui.ai[id];
    // what the AI took in from the project is undone with its words: the progress shows as new again
    if (SYNCING.has(a.action)) {
      try { Object.assign(ui.evidence, (await api("POST", `/api/evidence/${encodeURIComponent(id)}/unsync`)).status); }
      catch (e) { /* the words are back; the status refreshes on the next check */ }
    }
    applyState(s);
    paintEvidence();
    renderLibrary();
    const editor = edFor("entry", id);
    resetEd(editor);
    paintItem(editor, { flash: true });
    scheduleRender();
    renderChat();
    if (!quiet) toast(t("Restored to before the change"));
  } catch (e) { toast(t("Undo failed: {error}", { error: e.message })); }
}

// one entry: snapshot it first so the result can be compared and undone
// its AI buttons spin until the reply ends (aiRun)
// the buttons that write the resume: once the chat ends the window checks the resume itself, in the languages the
// button wrote (resume/api.py `check`): one page, each bullet within the Layout range; not so, the work goes back to
// the AI (aiCheck). The rest (interview questions, skill readings) don't change what the resume looks like.
const RESUME_WRITES = { polish: "lang", fit: "lang", translate: "target", rewrite: "all", sync: "all",
  batch_translate: "target", batch_fit: "subset", batch_sync: "all" };
function resumeCheck(action, entryId, extra = {}) {
  const which = RESUME_WRITES[action];
  if (!which) return null;
  const vid = ui.subsetId;
  const langs = which === "lang" ? [extra.lang || (subset() || {}).lang] : which === "target" ? [extra.target]
    : which === "subset" ? [(subset() || {}).lang] : null;
  return async () => {
    const r = await api("POST", `/api/subsets/${encodeURIComponent(vid)}/check`, { langs: (langs || []).filter(Boolean), entries: entryId ? [entryId] : null });
    return r.ok == null ? null : { ok: r.ok, say: r.say, again: r.again, shown: r.shown };
  };
}

async function aiEntry(action, entryId, extra = {}) {
  await aiRun("entry:" + entryId, async () => {
    await saveDraft();
    const snapshot = clone(entryById(entryId));
    delete ui.ai[entryId];
    const ok = await sendChat(extra.text || "", { action, entryId, target: extra.target, lang: extra.lang, path: extra.path, fresh: true });
    if (ok) ui.ai[entryId] = { chat: ui.chat.id, action, snapshot, done: false };
    return ok;
  }, resumeCheck(action, entryId, extra));
}

// a whole subset: snapshot every entry; each one Claude touches gets its own diff + undo
async function aiBatch(action, extra = {}) {
  await aiRun("batch", async () => {
    await saveDraft();
    const snaps = Object.fromEntries(entries().map((e) => [e.id, clone(e)]));
    const ok = await sendChat("", { action, target: extra.target, lang: extra.lang, fresh: true });
    if (ok) ui.batch = { chat: ui.chat.id, action, snaps };
    return ok;
  }, resumeCheck(action, null, extra));
}

function finishAi(chatId) {
  const touched = [];
  for (const [id, a] of Object.entries(ui.ai)) {
    if (a.chat !== chatId) continue;
    const now = clone(entryById(id) || {});
    // a later turn in the same chat (the window's check sent the work back) moves the result on; undo still goes
    // back to before the button
    if (!a.done || JSON.stringify(now) !== JSON.stringify(a.result)) { a.done = true; a.result = now; touched.push(id); }
  }
  if (ui.batch && ui.batch.chat === chatId) {
    const { snaps, action } = ui.batch;
    ui.batch = null;
    for (const e of entries()) {
      const before = snaps[e.id];
      if (before && JSON.stringify(before) !== JSON.stringify(e)) { ui.ai[e.id] = { chat: chatId, action, snapshot: before, result: clone(e), done: true }; touched.push(e.id); }
    }
    if (!touched.length) { toast(t("The AI didn't change any entry this time; see the chat")); return; }
  }
  if (!touched.length) return;
  renderChat();   // the reply was drawn before its changes were known: the list under it comes now
  const open = ui.sel.kind === "entry" && touched.includes(ui.sel.id);
  for (const id of touched) {   // each card Claude changed shows what changed, with undo
    const ed = ui.eds.get("entry:" + id);
    if (ed && !ed.dirty) { if (stale(ed)) resetEd(ed); paintItem(ed); }
  }
  const first = touched.find((id) => id !== ui.sel.id) || touched[0];
  if (!open || touched.length > 1) {
    const name = display((entryById(first) || {}).title) || entryLabel(entryById(first));
    toast(touched.length > 1 ? t("The AI changed {n} entries: the list under its reply opens each one, to keep or undo", { n: touched.length }) : t("The AI finished “{name}”", { name }),
      { ms: 6000, action: { label: t("View"), fn: () => showAiReview(first) } });
  }
}

// ---- language checks (mirror resume/model.py missing_text) ----
const CJK = /[぀-ヿ㐀-鿿가-힯]/;
function lacks(v, lang, bullet = false) {
  if (v && typeof v === "object") {
    const others = Object.entries(v).some(([k, x]) => k !== lang && x);
    return others && (bullet ? !(lang in v) : !v[lang]);
  }
  if (bullet && v) return !!langInfo(lang).cjk !== CJK.test(String(v));
  return false;
}
function missingIn(e, lang) {
  return ["title", "subtitle", "location"].some((k) => lacks(e[k], lang)) || (e.bullets || []).some((b) => lacks(b, lang, true));
}

// ---- line measurement ----
function inPreview(id) {
  const v = subset();
  if (!v) return false;
  const e = entryById(id);
  if (!e || (v.hide_sections || []).includes(e.section)) return false;
  return v.id === ALL || (v.entries || []).includes(id);
}
// {bulletIndex: {n, fill}}; undefined = not measured yet; null = not in the preview, cannot be measured
function measuredFor(id, lang) {
  if (ui.linesFor[lang] !== ui.subsetId) return undefined;
  if (!inPreview(id)) return null;
  return (ui.lines[lang] || {})[id] || {};
}
// How long a bullet may be, as a share of one line: never shorter than the least, never longer than the most, any
// length between is fine. Each subset sets it under Layout (resume/model.py bullet_range; 70-100% by default).
function lineRange() {
  const pct = (k, d) => { const v = parseFloat(layoutValue(k)); return Number.isFinite(v) ? v : d; };
  const lo = Math.min(Math.max(pct("bullet_min", 70), 0), 100) / 100;
  const hi = Math.min(Math.max(pct("bullet_max", 100), lo * 100, 50), 300) / 100;
  return [lo, hi];
}
// "long" / "short" / null (resume/model.py off_range): up to one line, a bullet that wraps is long whatever its width
function offRange(x) {
  if (!x) return null;
  const [lo, hi] = lineRange();
  return x.fill > hi + 1e-9 || (hi <= 1 && x.n > 1) ? "long" : x.fill < lo - 1e-9 ? "short" : null;
}
const isShort = (x) => offRange(x) === "short";
const offLine = (x) => !!offRange(x);
const pctOf = (x) => Math.round(x * 100);
// the bullets off their line in the preview: more than one line, or too short (`short: true`)
function longBullets(lang = (subset() || {}).lang) {
  if (ui.linesFor[lang] !== ui.subsetId) return [];
  const out = [];
  for (const [id, by] of Object.entries(ui.lines[lang] || {})) {
    const e = entryById(id);
    for (const [i, x] of Object.entries(by)) {
      // an untranslated bullet is flagged as missing, not measured against this language's line
      if (offLine(x) && (!e || bulletState((e.bullets || [])[i], lang) === "ok")) out.push({ id, index: +i, short: isShort(x), ...x });
    }
  }
  return out;
}
// The lines under an entry's title (resume/service.py meta_report; user, 2026-12-17: "副标题+技术关键词一行"): the line
// with the tech keywords (Classic: subtitle | tech) fills the range's least to 100% of one line; any other only
// stays on one line. kind: "tech" | "sub" | "link".
// Which sections the length range holds (resume/model.py section_fits; user, 2026-12-17: "长度要求是只约束实习经历和
// 项目经历的"): experience, internships and projects by default; the section's own switch wins.
const FIT_SECTIONS = ["experience", "internship", "internships", "work", "projects"];
const sectionFits = (s) => s.fit ?? FIT_SECTIONS.includes(String(s.id));
function fitToggle(s) {
  const on = sectionFits(s);
  return h("button", { class: "btn icon sm ghost fit-toggle" + (on ? " on" : ""), "aria-pressed": String(on),
    title: on ? t("Bullets and the subtitle and tech line in this section are held to the length range under Layout. Select to stop")
      : t("This section is not held to the length range (education, awards and the like are short by nature). Select to hold it"),
    onclick: () => { s.fit = !on; touch(); buildEditorKeepDraft(); } }, icon("compress"));
}

function metaOff(x, kind) {
  if (!x) return null;
  if (x.n > 1 || x.fill > 1 + 1e-9) return "long";
  return kind === "tech" && x.fill < lineRange()[0] - 1e-9 ? "short" : null;
}
function metaMeasured(id, lang) {
  if (ui.linesFor[lang] !== ui.subsetId || !inPreview(id)) return null;
  return (ui.meta[lang] || {})[id] || null;
}
// the line the Subtitle field sits on: in Classic the one with the tech keywords, elsewhere the title line
function subtitleLine(id, lang) {
  const m = metaMeasured(id, lang);
  if (!m) return null;
  const kind = m.sub ? "sub" : m.tech ? "tech" : null;
  return kind && { kind, ...m[kind] };
}
function metaProblems(lang = (subset() || {}).lang, only = null) {
  if (ui.linesFor[lang] !== ui.subsetId) return [];
  const out = [];
  const all = ui.meta[lang] || {};
  for (const [id, kinds] of only === null ? Object.entries(all) : [[only, all[only] || {}]]) {
    const e = entryById(id);
    if (!e || lacks(e.subtitle, lang)) continue;   // shown in another language for now: flagged as missing instead
    for (const [kind, x] of Object.entries(kinds)) { const off = metaOff(x, kind); if (off) out.push({ id, kind, off, ...x }); }
  }
  return out;
}
const metaName = (kind) => kind === "tech" ? t("Subtitle and tech line") : t("Line under the title");
function metaChip(id) {
  const x = subtitleLine(id, ui.editLang);
  if (!x) return h("span", { class: "line-chip meta-chip none", "data-meta": id });
  const pct = Math.round(x.fill * 100), lo = pctOf(lineRange()[0]);
  const off = metaOff(x, x.kind);
  const tip = x.kind === "tech"
    ? t("The subtitle and tech keywords share one line: it is {pct}% of a line and must fill {lo}–100%, never onto a second line", { pct, lo })
    : t("This line is {pct}% of a line and must stay on one line", { pct });
  if (off === "long") return h("span", { class: "line-chip meta-chip long", "data-meta": id, title: tip }, x.n > 1 ? t("{n} line", { n: x.n }, "{n} lines") : t("Too long"));
  if (off === "short") return h("span", { class: "line-chip meta-chip short", "data-meta": id, title: tip }, t("Short"));
  return h("span", { class: "line-chip meta-chip ok", "data-meta": id, title: tip }, t("{n} line", { n: 1 }, "{n} lines"));
}

// "2 bullets too long (over 100%), 1 too short (under 70%)": what the measurement found, in one phrase
function offLineText(list) {
  const long = list.filter((b) => !b.short).length, short = list.length - long;
  const [lo, hi] = lineRange();
  return [long && t("{n} bullet too long (over {hi}%)", { n: long, hi: pctOf(hi) }, "{n} bullets too long (over {hi}%)"),
    short && t("{n} bullet too short (under {lo}%)", { n: short, lo: pctOf(lo) }, "{n} bullets too short (under {lo}%)")].filter(Boolean).join(t(", "));
}

// the measurement changed: update chips and notes in place (never rebuild the form under the cursor)
function paintLines() {
  renderIssues();
  const L = ui.editLang;
  for (const card of document.querySelectorAll("#editor .doc-card")) {
    const ed = ui.eds.get(card.dataset.key);
    if (!ed || ed.kind !== "entry") continue;
    const e = ed.draft, m = measuredFor(e.id, L);
    for (const chip of card.querySelectorAll(".bullets-box .line-chip")) {
      const i = +chip.dataset.line;
      chip.replaceWith(lineChip(i, m, bulletState(e.bullets[i], L)));
    }
    for (const chip of card.querySelectorAll(".meta-chip")) chip.replaceWith(metaChip(e.id));
    const notes = card.querySelector(".bullet-notes");
    if (notes) notes.replaceChildren(...bulletNotes(e));
  }
}

// ================================================================ chat: see chat.js

// ================================================================ right: preview
const SLIDERS = [
  ["font_size", "Font size", 8, 13, 0.1, "pt"],
  ["line_spread", "Line spacing", 0.8, 1.4, 0.01, "×"],
  ["margin_x", "Side margins", 0.4, 3, 0.05, "cm"],
  ["margin_y", "Top & bottom margins", 0.4, 3, 0.05, "cm"],
  ["section_sep", "Section spacing", 0, 20, 0.5, "pt"],
  ["entry_sep", "Entry spacing", 0, 14, 0.5, "pt"],
  ["item_sep", "Bullet spacing", 0, 8, 0.25, "pt"],
];

function layoutValue(key) {
  const v = subset();
  const L = (v && v.layout) || {};
  return L[key] ?? S.layout_defaults[key];
}

let layoutBuiltFor = null;
function renderPreviewToolbar() {
  const v = subset();
  ui.w.tpl.setOptions((S.templates || []).map((tp) => ({ value: tp.id, label: tp.name, desc: t(tp.description) })), v ? v.template : null);
  ui.w.tpl.disabled = !v;
  const shown = [...new Set([...langs(), ...(v && v.lang ? [v.lang] : [])])];
  $("#lang-seg").replaceChildren(...shown.map((l) => h("button", { class: v && v.lang === l ? "on" : "", disabled: !v,
    title: v ? t("Preview and export in {lang}", { lang: langName(l) }) : "", onclick: () => mutateSubset((x) => { x.lang = l; }) }, langShort(l))),
    h("button", { class: "seg-add", title: t("Add or manage resume languages"), "aria-label": t("Add or manage resume languages"), "aria-haspopup": "menu",
      onclick: (e) => openLangMenu(e.currentTarget) }, icon("plus")));
  $("#layout-toggle").classList.toggle("on", ui.layoutOpen);
  $("#layout-toggle").disabled = !v;
  $("#export-btn").disabled = !v;
  $("#layout-panel").classList.toggle("hidden", !ui.layoutOpen || !v);
  if (!v) { layoutBuiltFor = null; return; }
  if (layoutBuiltFor !== v.id) buildLayoutPanel();
  updateLayoutPanel();
  renderIssues();
}

function buildLayoutPanel() {
  layoutBuiltFor = ui.subsetId;
  const reset = (key) => h("button", { class: "btn icon sm ghost", title: t("Reset to default"), "data-reset": key, onclick: () => queueLayout(key, undefined, 0) }, icon("undo"));
  ui.w.accent = colorField({
    value: layoutValue("accent"), onChange: (c) => queueLayout("accent", c, 0), onReset: () => queueLayout("accent", undefined, 0),
    isDefault: () => !((subset() || {}).layout || {}).accent,
  });
  $("#layout-panel").replaceChildren(
    ...SLIDERS.map(([key, label, min, max, step, unit]) => {
      const val = h("span", { class: "val" });
      const input = h("input", { type: "range", min, max, step, "data-key": key, "aria-label": t(label),
        oninput: (ev) => { val.textContent = ev.target.value + unit; queueLayout(key, parseFloat(ev.target.value)); } });
      return h("div", { class: "ctl" }, h("span", null, t(label)), input, val, reset(key));
    }),
    lengthControl(),
    h("div", { class: "ctl" }, h("span", null, t("Accent colour")), ui.w.accent.el, h("span"), reset("accent")),
    h("div", { class: "ctl" }, h("span", null, t("Paper")), h("div", { id: "ctl-paper" }), h("span"), reset("paper")),
    fontControl("font", t("Latin font"), reset),
    fontControl("cjk_font", t("CJK font"), reset));
}

// ---- the bullet length range: never shorter than the least, never longer than the most (resume/model.py bullet_range)
function lengthControl() {
  const box = (key, min, max) => h("input", { type: "text", class: "len-pct", id: "ctl-" + key, inputmode: "numeric", spellcheck: "false", autocomplete: "off",
    // ↑/↓ step by 5, as a number box would, without its system spinner
    onkeydown: (ev) => {
      const d = { ArrowUp: 5, ArrowDown: -5 }[ev.key];
      if (!d) return;
      ev.preventDefault();
      const n = Math.round(parseFloat(ev.target.value));
      ev.target.value = (Number.isFinite(n) ? n : layoutValue(key)) + d;
      ev.target.dispatchEvent(new Event("change"));
    },
    "aria-label": key === "bullet_min" ? t("Shortest a bullet may be, % of a line") : t("Longest a bullet may be, % of a line"),
    onchange: (ev) => {
      const n = Math.round(parseFloat(ev.target.value));
      if (!Number.isFinite(n)) { ev.target.value = layoutValue(key); return; }
      const [lo, hi] = lineRange();
      const v = key === "bullet_min" ? Math.min(Math.max(n, 0), 100, pctOf(hi)) : Math.min(Math.max(n, pctOf(lo), 50), 300);
      ev.target.value = v;
      queueLayout(key, v, 0);
    } });
  return h("div", { class: "ctl len-ctl", title: t("How long each bullet may be, as a share of one line. 100% is a full line; over 100% lets a bullet run onto a second line. The line marks, the checks and the AI all follow it.") },
    h("span", null, t("Bullet length")),
    h("div", { class: "len-range" }, box("bullet_min", 0, 100), h("span", { class: "len-dash" }, "–"), box("bullet_max", 50, 300), h("span", { class: "len-unit" }, t("% of a line"))),
    h("button", { class: "btn icon sm ghost", title: t("Reset to default"), "data-reset": "bullet_min,bullet_max",
      onclick: () => { queueLayout("bullet_min", undefined, 0); queueLayout("bullet_max", undefined, 0); } }, icon("undo")));
}
function openLengthRange() {
  ui.layoutOpen = true;
  renderPreviewToolbar();
  const el = $("#ctl-bullet_max");
  if (el) { el.scrollIntoView({ block: "nearest" }); el.focus(); el.select(); }
}

// ---- font pickers: installed fonts from the server, plus "Custom…" for any other font name
const CUSTOM_FONT = "\u0000custom";
const FONT_GROUPS = { serif: "Serif", sans: "Sans serif", kai: "Kai / Fangsong", fang: "Kai / Fangsong" };
const CJK_FONT_LANGS = { zh: "简体中文", "zh-tw": "繁體中文", ja: "日本語", ko: "한국어" };
ui.fontPick = {};
function fontControl(key, label, reset) {
  const input = h("input", { type: "text", class: "hidden", id: `ctl-${key}-custom`, spellcheck: "false", "aria-label": t("{label} (custom)", { label }),
    placeholder: t("Name of an installed font"),
    onchange: (ev) => { const name = ev.target.value.trim(); if (name) queueLayout(key, name, 0); ev.target.classList.add("hidden"); },
    // left empty: nothing was picked, and the menu says the font in use again
    onblur: (ev) => { if (!ev.target.value.trim() && subset()) { ev.target.classList.add("hidden"); updateFontControls(subset()); } } });
  const sel = uiSelect({ id: `ctl-${key}`, label, menuWidth: 320,
    onChange: (v) => {
      if (v === CUSTOM_FONT) { input.classList.remove("hidden"); input.value = ""; input.focus(); return; }
      input.classList.add("hidden");
      queueLayout(key, v || undefined, 0);
    } });
  ui.fontPick[key] = { sel, input };
  return h("div", { class: "ctl" }, h("span", null, label), h("div", { class: "font-pick" }, sel.el, input), reset(key));
}

function updateFontControls(v) {
  const F = S.fonts || { latin: [], cjk: [] };
  const info = langInfo(v.lang);
  const script = info.script || "latin";
  const wide = info.cjk || script === "greek" || script === "cyrillic";
  const cjkDefault = (F.default_cjk_by_script || {})[info.cjk ? script : "zh"] || F.default_cjk;
  const defaults = {
    font: t("Default: {font}", { font: wide ? (F.default_latin_cjk || "Latin Modern Roman") : "Latin Modern Roman" }),
    cjk_font: t("Default: {font}", { font: (F.cjk.find((f) => f.name === cjkDefault) || { label: cjkDefault }).label }),
  };
  const fontGroup = (f) => (f.lang ? `${CJK_FONT_LANGS[f.lang] || f.lang} · ` : "") + t(FONT_GROUPS[f.kind] || "Serif");
  for (const [key, list] of [["font", F.latin], ["cjk_font", F.cjk]]) {
    const pick = ui.fontPick[key];
    if (!pick) continue;
    const cur = (v.layout || {})[key] || null;
    const known = list.some((f) => f.name === cur);
    const mine = key === "cjk_font" && info.cjk ? [...list.filter((f) => f.lang === script), ...list.filter((f) => f.lang !== script)] : list;
    const opts = [{ value: null, label: defaults[key], desc: key === "font" && wide ? t("A serif that covers this language, matched in weight") : t("Follows the template") },
      ...mine.map((f) => ({ value: f.name, label: f.label, hint: f.label !== f.name ? f.name : "", desc: f.desc ? t(f.desc) : "", group: fontGroup(f) }))];
    if (cur && !known) opts.push({ value: cur, label: cur, desc: t("Custom font"), group: t("Custom") });
    opts.push({ value: CUSTOM_FONT, label: t("Custom…"), desc: t("Type the name of any font installed on this computer"), group: t("Custom") });
    pick.sel.setOptions(opts, cur);
    if (document.activeElement !== pick.input) pick.input.classList.add("hidden");
  }
}

function updateLayoutPanel() {
  const v = subset();
  if (!v) return;
  const active = document.activeElement;
  const set = (el, value) => { if (el && el !== active) el.value = value; };
  const paper = layoutValue("paper");
  $("#ctl-paper").replaceChildren(uiSeg([{ value: "a4", label: "A4", tip: t("21 × 29.7 cm, used in most of the world") }, { value: "letter", label: "Letter", tip: t("8.5 × 11 in, used in North America") }],
    paper, (p) => queueLayout("paper", p, 0), { label: t("Paper") }));
  updateFontControls(v);
  if (ui.w.accent) ui.w.accent.value = layoutValue("accent");
  for (const [key, , , , , unit] of SLIDERS) {
    const input = document.querySelector(`#layout-panel input[data-key="${key}"]`);
    if (!input) continue;
    set(input, layoutValue(key));
    syncRange(input);
    input.nextSibling.textContent = (input === active ? input.value : layoutValue(key)) + unit;
  }
  for (const key of ["bullet_min", "bullet_max"]) set(document.getElementById("ctl-" + key), layoutValue(key));
  for (const b of document.querySelectorAll("#layout-panel [data-reset]")) b.disabled = !b.dataset.reset.split(",").some((k) => (v.layout || {})[k] !== undefined);
}

const pendingLayout = {};
let layoutTimer = null;
function queueLayout(key, value, delay = 300) {
  pendingLayout[key] = value;
  clearTimeout(layoutTimer);
  layoutTimer = setTimeout(flushLayout, delay);
}
function flushLayout() {
  clearTimeout(layoutTimer);
  const patch = { ...pendingLayout };
  if (!Object.keys(patch).length) return Promise.resolve(true);
  for (const k in pendingLayout) delete pendingLayout[k];
  return mutateSubset((x) => {
    x.layout = x.layout || {};
    for (const [k, val] of Object.entries(patch)) { if (val === undefined) delete x.layout[k]; else x.layout[k] = val; }
  }).then((ok) => { updateLayoutPanel(); if ("bullet_min" in patch || "bullet_max" in patch) paintLines(); return ok; });
}

function scheduleRender(delay = 600) {
  clearTimeout(ui.render.timer);
  ui.render.timer = setTimeout(doRender, delay);
}

async function doRender() {
  const r = ui.render;
  if (!ui.subsetId) { clearPages(); setBadge(null); return; }
  if (viewingKept()) return;   // it shows a kept version, not now
  if (r.busy) { r.again = true; return; }
  r.busy = true;
  const vid = ui.subsetId;
  // an unchanged resume comes back at once without compiling: don't flash "Rendering" for it
  // (another job's badge is wrong right away, so that one is cleared at once)
  const busyTimer = setTimeout(() => setBadge({ busy: true }), r.last && r.last.subset === vid ? 250 : 0);
  const measured = measureEditLang(vid);   // compiles alongside the preview, not after it
  try {
    const res = await api("POST", `/api/subsets/${encodeURIComponent(vid)}/render`);
    clearTimeout(busyTimer);
    if (vid === ui.subsetId && !viewingKept()) {
      r.last = res;
      if (res.ok) { ui.wide = res.wide || []; ui.lacking = res.lacking || []; ui.lines[res.lang] = res.lines || {}; ui.meta[res.lang] = res.meta || {}; ui.linesFor[res.lang] = vid; ui.missing = res.missing || []; }
      await showPages(res);
      setBadge(res);
      paintLines();
    }
  } catch (e) {
    clearTimeout(busyTimer);
    if (vid === ui.subsetId && !viewingKept()) setBadge({ ok: false, errors: [e.message] });   // another one is shown by now
  } finally {
    await measured;
    r.busy = false;
    if (r.again) { r.again = false; doRender(); }
  }
}

// The preview shows one language; when the form edits the other one, measure that too
// (same template and layout, no images), so every bullet's line count matches what is typed.
async function measureEditLang(vid) {
  const v = subset();
  const L = ui.editLang;
  if (!v || v.id !== vid || langs().length < 2 || L === v.lang) return;
  try {
    const res = await api("POST", `/api/subsets/${encodeURIComponent(vid)}/measure`, { lang: L });
    if (vid === ui.subsetId && res.ok) { ui.lines[L] = res.lines || {}; ui.meta[L] = res.meta || {}; ui.linesFor[L] = vid; paintLines(); }
  } catch (_) { /* the preview's own errors are shown already */ }
}

// The strip under the toolbar: what still needs attention in this subset, each with a fix.
function renderIssues() {
  const box = $("#issues");
  const v = subset();
  if (!v || !S || viewingKept()) { box.classList.add("hidden"); return; }   // they're about now, not a kept version
  const lang = v.lang;
  const long = longBullets(lang);
  const metas = metaProblems(lang);
  const missing = (ui.missing || []).filter((m) => entryById(m.id));
  const items = [];
  if (long.length || metas.length) {
    const offHint = (x, short) => `${short ? t("Short") : x.n > 1 ? t("{n} line", { n: x.n }, "{n} lines") : t("Too long")} · ${Math.round(x.fill * 100)}%`;
    items.push(h("button", { class: "issue warn", "aria-haspopup": "menu", onclick: (ev) => openMenu(ev.currentTarget, [
      long.length && { header: t("{lang} bullets out of the length range ({lo}–{hi}% of a line)", { lang: langName(lang), lo: pctOf(lineRange()[0]), hi: pctOf(lineRange()[1]) }) },
      ...long.map((b) => { const e = entryById(b.id); return { label: t("{name} · bullet {n}", { name: display(e.title) || entryLabel(e), n: b.index + 1 }), hint: offHint(b, b.short), icon: "compress", onClick: () => jumpToBullet(b.id, b.index, lang) }; }),
      metas.length && { header: t("{lang} lines under a title out of range (the subtitle and tech line: {lo}–100% of one line)", { lang: langName(lang), lo: pctOf(lineRange()[0]) }) },
      ...metas.map((m) => { const e = entryById(m.id); return { label: `${display(e.title) || entryLabel(e)} · ${metaName(m.kind)}`, hint: offHint(m, m.off === "short"), icon: "compress", onClick: () => jumpToSubtitle(m.id, lang) }; }),
      "sep",
      { label: t("Let AI adjust them all"), icon: "sparkle", disabled: !ui.chat.available, onClick: () => aiBatch("batch_fit") },
      { label: t("Change the range…"), hint: t("Layout"), icon: "sliders", onClick: openLengthRange },
    ].filter((x) => x), { minWidth: 280 }) }, icon("compress"), [offLineText(long), metas.length && t("{n} line under a title out of range", { n: metas.length }, "{n} lines under a title out of range")].filter(Boolean).join(t(", "))));
  }
  if (missing.length && langs().length > 1) {
    items.push(h("button", { class: "issue", "aria-haspopup": "menu", onclick: (ev) => openMenu(ev.currentTarget, [
      { header: t("These entries lack {lang} and show another language for now", { lang: langName(lang) }) },
      ...missing.map((m) => { const e = entryById(m.id); return { label: display(e.title) || entryLabel(e), hint: m.bullets && m.bullets.length ? t("{n} bullet", { n: m.bullets.length }, "{n} bullets") : t("title etc."), icon: "translate", onClick: () => { ui.editLang = lang; select("entry", m.id); } }; }),
      "sep",
      { label: t("Let AI fill in the {lang} version", { lang: langName(lang) }), icon: "sparkle", disabled: !ui.chat.available, onClick: () => aiBatch("batch_translate", { target: lang }) },
    ], { minWidth: 280 }) }, icon("translate"), t("{n} entry lacks {lang}", { n: missing.length, lang: langName(lang) }, "{n} entries lack {lang}")));
  }
  items.push(...pageIssues());
  box.replaceChildren(...items);
  box.classList.toggle("hidden", !items.length);
}

// what the page can't show, found while it was set (resume/render/latex.py): text past the margin, which a one-page
// badge says nothing about, and characters the fonts have no shape for
function pageIssues() {
  const out = [];
  const wide = (ui.wide || []).map((w) => {
    const e = entryById(w.where), sec = w.where.startsWith("s:") ? sectionById(w.where.slice(2)) : null;
    if (w.where && !e && !sec) return null;   // deleted since
    return { label: e ? display(e.title) || entryLabel(e) : sec ? display(sec.title) || sec.id : t("Profile"), icon: "alert",
      onClick: () => (e ? select("entry", e.id) : select(sec ? "sections" : "profile")) };
  }).filter(Boolean);
  if (wide.length) {
    out.push(h("button", { class: "issue warn", "aria-haspopup": "menu", onclick: (ev) => openMenu(ev.currentTarget, [
      { header: t("Text here runs past the right margin and may be cut off. Please shorten it, or break up a long web address or word") }, ...wide,
    ], { minWidth: 280 }) }, icon("alert"), t("{n} place runs past the margin", { n: wide.length }, "{n} places run past the margin")));
  }
  const lacking = ui.lacking || [];
  if (lacking.length) {
    const v = subset();
    const inIt = (x) => lacking.some((c) => JSON.stringify(x).includes(c));
    const mine = (isAll() ? entries() : (v.entries || []).map(entryById).filter(Boolean)).filter((e) => inIt([e.title, e.subtitle, e.location, e.link, e.bullets, e.tech]));
    out.push(h("button", { class: "issue warn", "aria-haspopup": "menu", onclick: (ev) => openMenu(ev.currentTarget, [
      { header: t("The resume's fonts lack these characters and print an empty box instead. Please remove them, or choose another font") },
      ...mine.map((e) => ({ label: display(e.title) || entryLabel(e), icon: "alert", onClick: () => select("entry", e.id) })),
      (inIt((doc().profile || {}).contacts || []) || inIt([(doc().profile || {}).name, v.headline])) && { label: t("Profile"), icon: "alert", onClick: () => select("profile") },
      "sep",
      { label: t("Choose another font…"), hint: t("Layout"), icon: "sliders", onClick: () => { ui.layoutOpen = true; renderPreviewToolbar(); } },
    ].filter(Boolean), { minWidth: 280 }) }, icon("alert"), t("Characters that cannot be printed: {chars}", { chars: lacking.join(" ") })));
  }
  return out;
}

async function jumpToSubtitle(id, lang) {
  if (langs().includes(lang) && ui.editLang !== lang) { ui.editLang = lang; if (docMode()) paintDocument(); }
  await select("entry", id);
  const card = document.querySelector(`#editor .doc-card[data-key="entry:${CSS.escape(id)}"]`) || document;
  const input = card.querySelector('input[data-key="subtitle"]');
  if (input) { input.scrollIntoView({ block: "center", behavior: "smooth" }); input.focus(); }
}

async function jumpToBullet(id, index, lang) {
  if (langs().includes(lang) && ui.editLang !== lang) { ui.editLang = lang; if (docMode()) paintDocument(); }
  await select("entry", id);
  const ta = document.querySelector(`#bullets textarea[data-bullet="${index}"]`);
  if (ta) { ta.scrollIntoView({ block: "center", behavior: "smooth" }); ta.focus(); ta.closest(".bullet").classList.add("pulse"); }
}

function setBadge(res) {
  const b = $("#page-badge");
  const errs = $("#render-errors");
  errs.classList.add("hidden");
  if (!res) { b.className = "badge"; b.textContent = ""; return; }
  if (res.busy) { b.className = "badge busy"; b.textContent = t("Rendering"); return; }
  if (res.ok && res.subset === ALL) {
    b.className = "badge info";
    b.replaceChildren(`${t("All entries")} · ${t("{n} page", { n: res.pages }, "{n} pages")}`);
    setTip(b, t("ALL isn't limited to one page; make the resumes you send as subsets"));
  } else if (res.ok) {
    const one = res.pages === 1;
    b.className = "badge " + (one ? "ok" : "bad");
    b.replaceChildren(icon(one ? "check" : "alert"), one ? t("{n} page", { n: 1 }, "{n} pages") : `${t("{n} page", { n: res.pages }, "{n} pages")} · ${t("over one page")}`);
    setTip(b, one ? t("Rendered in {s}s", { s: res.seconds }) : t("Try a smaller font size, margins or spacing under Layout, or one entry fewer in this subset"));
  } else {
    b.className = "badge bad";
    b.replaceChildren(icon("alert"), t("Rendering failed"));
    errs.textContent = (res.errors || []).join("\n");
    errs.classList.remove("hidden");
  }
}

function clearPages() { $("#pages").replaceChildren(); }

function paperWidthPx() {
  const inches = layoutValue("paper") === "letter" ? 8.5 : 8.27;
  return inches * 96;
}

function pageWidth() {
  if (ui.zoom === "fit") return Math.max(160, $("#canvas").clientWidth - 48);   // the pages' own margins: "fit" never scrolls sideways
  return paperWidthPx() * ui.zoom;
}

function applyZoom() {
  const w = pageWidth();
  for (const p of document.querySelectorAll("#pages .page")) p.style.width = w + "px";
  $("#zoom-fit").textContent = ui.zoom === "fit" ? t("Fit") : Math.round(ui.zoom * 100) + "%";
}

function setZoom(z) {
  if (z === "fit") ui.zoom = "fit";
  else ui.zoom = Math.min(3, Math.max(0.3, Math.round(z * 10) / 10));
  store("zoom", String(ui.zoom));
  applyZoom();
}

function currentZoomFactor() { return ui.zoom === "fit" ? pageWidth() / paperWidthPx() : ui.zoom; }

async function showPages(res) {
  const box = $("#pages");
  if (!res.ok) return; // keep the last good preview on errors
  const shown = res.subset + (res.version ? "@v" + res.version : "");
  if (res.cached && box.dataset.subset === shown && box.children.length) return; // same pages already shown
  box.dataset.subset = shown;
  const base = `/api/subsets/${encodeURIComponent(res.subset)}` + (res.version ? `/versions/${res.version}` : "");
  if (!res.images) { // no pdftoppm: fall back to the browser's PDF viewer
    box.replaceChildren(h("iframe", { class: "pdf-frame", src: `${base}/pdf?t=${res.stamp}#view=FitH`, style: "height:calc(100vh - 150px)" }));
    return;
  }
  const imgs = await Promise.all(Array.from({ length: res.images }, (_, i) => new Promise((resolve) => {
    const img = new Image();
    img.alt = t("Page {n}", { n: i + 1 });
    img.onload = img.onerror = () => resolve(img);
    img.src = `${base}/page/${i + 1}?t=${res.stamp}`;
  })));
  const w = pageWidth();
  const all = res.subset === ALL;
  box.replaceChildren(...imgs.map((img, i) => h("div", { class: "page" + (i > 0 && !all ? " overflow" : ""), style: `width:${w}px` },
    res.images > 1 ? h("span", { class: "plabel" }, i === 0 || all ? t("Page {n}", { n: i + 1 }) : `${t("Page {n}", { n: i + 1 })} · ${t("over one page")}`) : null, img)));
}

async function openExported(path) {
  const r = await api("POST", "/api/reveal", { path }).catch(() => ({}));
  if (!r.ok) toast(t("The folder could not be opened: {path}", { path }), { ms: 6000 });
}

async function exportPdf() {
  if (viewingKept()) return exportVersion(VS.viewing.subset, VS.viewing.n);   // what the preview shows
  const saved = await saveDraft();
  $("#export-btn").disabled = true;
  try {
    const r = await api("POST", `/api/subsets/${encodeURIComponent(ui.subsetId)}/export`);
    if (!r.ok) { setBadge(r); toast(t("Export failed; see the error above the preview")); return; }
    setBadge(r);
    await showPages(r);
    const file = r.exported.pdf.split(/[\\/]/).pop();
    toast(!saved ? t("Exported {file} without your latest edits, which are not saved yet", { file })
      : r.pages > 1 ? t("Exported {file} (note: {n} pages)", { file, n: r.pages }) : t("Exported {file}", { file }),
    { ms: 6000, warn: !saved, action: { label: t("Open folder"), fn: () => openExported(r.exported.pdf) } });
  } catch (e) { toast(t("Export failed: {error}", { error: e.message })); }
  finally { $("#export-btn").disabled = !subset(); }
}

// ================================================================ layout: resizable panes
function initGutters() {
  const ws = $("#workspace");
  const load = (k, d) => { const v = parseFloat(store(k)); return Number.isFinite(v) ? v : d; };
  const setLeft = (px) => { ws.style.setProperty("--w-left", px + "px"); };
  const setRight = (px) => { ws.style.setProperty("--w-right", px + "px"); };
  const lw = load("w-left", 0), rw = load("w-right", 0);
  if (lw) setLeft(lw);
  if (rw) setRight(rw);
  for (const g of document.querySelectorAll(".gutter")) {
    const side = g.dataset.gutter;
    g.addEventListener("dblclick", () => {
      ws.style.removeProperty(side === "left" ? "--w-left" : "--w-right");
      store(side === "left" ? "w-left" : "w-right", null);
      applyZoom();
    });
    g.addEventListener("mousedown", (e) => {
      e.preventDefault();
      g.classList.add("drag");
      document.body.classList.add("resizing");
      const move = (ev) => {
        const W = window.innerWidth;
        if (side === "left") { const px = Math.min(560, Math.max(240, ev.clientX)); setLeft(px); store("w-left", px); }
        else { const px = Math.min(W - 700, Math.max(340, W - ev.clientX)); setRight(px); store("w-right", px); }
        applyZoom();
      };
      const up = () => { g.classList.remove("drag"); document.body.classList.remove("resizing"); window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up); };
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    });
  }
  new ResizeObserver(() => { if (ui.zoom === "fit") applyZoom(); }).observe($("#canvas"));
}

// ================================================================ wiring
// resolves once the events are connected the first time and what came before them has been caught up
function connect() {
  const es = new EventSource("/api/events");
  ui.events = es;   // whether the page is listening (a failed test reports it: tests/conftest.py)
  // nothing to show while connected; a strip only when the background service is gone. The short
  // delay keeps it from flashing when the page reloads or the network hiccups.
  const bar = $("#offline");
  let timer = null, first;
  const opened = new Promise((r) => { first = r; });
  // what was told before the events reached this page (it opened, or got the connection back) is fetched: a reply
  // started meanwhile showed only "Working…", its steps and its question never came (CI, 2026-12-01)
  es.onopen = () => {
    clearTimeout(timer); timer = null; bar.classList.add("hidden");
    if (S) { saveAll(); refresh(); checkEvidence(); }   // what failed while the service was away goes first
    chatCatchUp().finally(first);
  };
  es.onerror = () => {
    if (timer || !bar.classList.contains("hidden")) return;
    timer = setTimeout(() => {
      timer = null;
      bar.replaceChildren(icon("alert"), h("span", null, t("Lost the connection to Resume Studio's background service; reconnecting… Changes you make now may not be saved.")));
      bar.classList.remove("hidden");
    }, 1500);
  };
  es.addEventListener("file", (m) => {
    jobsAfterResumeChange();   // the window's own saves too: the tool's CV, subset ranking, profile freshness
    fillAfterResumeChange();   // what each online profile should say
    const d = JSON.parse(m.data);
    huntAfterResumeChange(d.digest);   // the matching roles' scores, worked out from the resume as it is now
    if (S && d.digest === S.digest) return;
    refresh();
  });
  es.addEventListener("evidence", () => checkEvidence(true));
  es.addEventListener("skills", () => refresh());   // the AI's reading of the fact layer is done: the notes count as read
  listenChat(es);
  listenJobs(es);
  listenFill(es);
  listenHunt(es);
  listenPlan(es);
  listenInterview(es);
  listenPlugins(es);
  return opened;
}

function wire() {
  initTips();
  initContextMenu();
  initDialogs();

  ui.w.subset = uiSelect({ id: "subset-select", cls: "subset", label: t("ALL or a subset"), menuWidth: 300,
    title: t("ALL = every entry; the others are subsets of it"), onChange: (v) => switchSubset(v) });
  $("#subset-slot").replaceWith(ui.w.subset.el);
  $("#subset-menu-btn").append(icon("more"));
  $("#subset-menu-btn").onclick = openSubsetMenu;

  ui.w.tpl = uiSelect({ id: "tpl-select", label: t("Template"), menuWidth: 300, onChange: (tp) => mutateSubset((x) => { x.template = tp; }) });
  $("#tpl-slot").replaceWith(ui.w.tpl.el);
  $("#layout-toggle").prepend(icon("sliders"));
  $("#settings-btn").append(icon("settings"));
  $("#settings-btn").onclick = openSettings;
  $("#layout-toggle").onclick = () => { ui.layoutOpen = !ui.layoutOpen; store("layoutOpen", ui.layoutOpen ? "1" : "0"); renderPreviewToolbar(); };
  $("#zoom-in").append(icon("zoomIn"));
  $("#zoom-out").append(icon("zoomOut"));
  $("#zoom-in").onclick = () => setZoom(currentZoomFactor() + 0.1);
  $("#zoom-out").onclick = () => setZoom(currentZoomFactor() - 0.1);
  $("#zoom-fit").onclick = () => setZoom(ui.zoom === "fit" ? 1 : "fit");
  $("#export-btn").onclick = exportPdf;

  wireChat();

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); saveDraft(); }
    // a dialog is in front: nothing behind it opens, closes or changes
    if (topDialog()) { if ((e.ctrlKey || e.metaKey) && !e.altKey && /^[1-9j,]$/i.test(e.key)) e.preventDefault(); return; }
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "j") { e.preventDefault(); setChatPane(!chatShown()); }
    if ((e.ctrlKey || e.metaKey) && e.key === ",") { e.preventDefault(); openSettings(); }
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && ["1", "2", "3", "4", "5"].includes(e.key) && (e.key !== "2" || jobsOn())) { e.preventDefault(); setWorkspace({ 1: "resume", 2: "jobs", 3: "fill", 4: "plan", 5: "interview" }[e.key]); }
    // Ctrl+6…9: the plugins' workspaces, in the top bar's order (web/plugins.js)
    else if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && /^[6-9]$/.test(e.key) && pluginsInBar()[e.key - 6]) { e.preventDefault(); setWorkspace("p." + pluginsInBar()[e.key - 6].id); }
    if (e.key === "Escape" && !Float.cur && ui.layoutOpen && !$("#modal-root").firstChild) { ui.layoutOpen = false; renderPreviewToolbar(); }
  });
  window.addEventListener("beforeunload", () => {
    leaving = true;
    setTimeout(() => { leaving = false; }, 0);   // only while the page goes
    const field = document.activeElement;
    if (field && field.matches && field.matches("input, textarea")) field.blur();   // a field saved when it is left
    saveDraft();
    ivFlushAll();
  });
  $("#editor").addEventListener("scroll", spyNow, { passive: true });
  document.body.dataset.outline = outlinePinned() ? "rail" : "strip";
  document.body.dataset.preview = previewShown() ? "on" : "off";
  // projects change while the window is in the background: look again when the user comes back
  window.addEventListener("focus", () => checkEvidence(true));
  document.addEventListener("visibilitychange", () => { if (!document.hidden) checkEvidence(true); });
  setInterval(() => { if (!document.hidden) checkEvidence(); }, 5 * 60 * 1000);
}

// resolves a moment after the page is on screen (two frames drawn); at most 3 s when it never says so
function onScreen() {
  return new Promise((done) => {
    let went = false;
    const go = () => {
      if (went) return;
      went = true;
      requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(done, 120)));
      setTimeout(done, 400);   // a page the browser keeps hidden draws no frames: it must not wait forever
    };
    const t = setTimeout(go, 3000);
    const on = () => { if (document.visibilityState === "visible") { clearTimeout(t); document.removeEventListener("visibilitychange", on); go(); } };
    document.addEventListener("visibilitychange", on);
    on();
  });
}

// The data file can't be read (another program's, broken by hand): the window says so and offers another one, rather
// than staying blank. The file itself is never touched.
function cannotOpen(why) {
  $("#modal-root").replaceChildren(h("div", { class: "modal-back" },
    h("div", { class: "modal", role: "alertdialog", "aria-modal": "true", "aria-label": t("The data file could not be opened"), id: "cannot-open" },
      h("h3", null, t("The data file could not be opened")), h("p", null, why),
      h("div", { class: "acts" },
        h("button", { class: "btn", onclick: () => location.reload() }, icon("refresh"), t("Try again")),
        h("button", { class: "btn", onclick: () => changeDataFile("new") }, t("New…")),
        h("button", { class: "btn primary", onclick: () => changeDataFile("open") }, t("Open another…"))))));
  api("POST", "/api/drawn").catch(() => {});
}

(async function main() {
  ui.zoom = store("zoom") && store("zoom") !== "fit" ? parseFloat(store("zoom")) : "fit";
  ui.layoutOpen = store("layoutOpen") === "1";
  wire();
  initGutters();
  let first;
  try { first = await api("GET", "/api/state"); } catch (e) { cannotOpen(e.message); return; }
  applyState(first);
  await loadPlugins();   // their tabs are part of the first screen (web/plugins.js)
  const switched = store("dataSwitched");
  if (switched) {
    store("dataSwitched", null);
    const msg = { new: t("Started a new data file: {path}", { path: S.data_path }), open: t("Opened {path}", { path: S.data_path }),
      moved: t("Your data is now in {path}", { path: S.data_path }),
      "moved-left": t("Your data is now in {path}. A few old files were still in use and stayed behind; delete them when the window is closed.", { path: S.data_path }) };
    toast(msg[switched] || msg.open, { ms: switched === "moved-left" ? 9000 : 5000 });
  }
  // the resume's document is painted first only when the window opens on it: opened on another workspace, it is
  // painted hidden once the window shows (laid out on screen, it held the first screen 0.3 s: 2026-11-13)
  const onResume = !["jobs", "fill", "plan", "interview"].includes(store("ws")) && !wsPlugin(store("ws"));
  if (onResume) select("profile");
  initWorkspaces();
  // opened on Applying: the window shows with its table, not with "Loading…" (asked for in the <head>, the answer
  // is usually here by now); a slow one doesn't keep the window hidden for more than a second
  if (W.ws === "fill" && H.loading) await Promise.race([H.loading, new Promise((r) => setTimeout(r, 1000))]);
  // the first screen is drawn: the window, hidden until now, shows (resume/app.py /api/drawn). What loads next
  // (jobs, chats, the preview) waits until it is on screen: that work keeps Python busy, and a window shown
  // meanwhile drew its title bar late (2026-11-11)
  await api("POST", "/api/drawn").catch(() => {});
  await onScreen();
  if (!onResume) select("profile");
  const connected = connect();
  const chats = loadChats().catch(() => {});
  loadJobs({ quiet: true });
  loadClaudeInfo();
  checkEvidence();
  scheduleRender(0);
  // tests wait for this before setting a state that the first loads (chats, the evidence check, the catch-up once
  // the events connect) would overwrite
  Promise.allSettled([chats, connected]).then(() => { ui.started = true; });
})();
