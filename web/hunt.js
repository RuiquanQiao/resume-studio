// The Applying workspace (Ctrl+3), Resume Studio's own job-hunt tracker (docs/JOB_HUNT.md): three tables
// under tabs — applications (one per company + role, with their progress), companies (what they are, their
// roles in order of preference, the sign-up on their own careers site) and platforms (the online profiles
// autofill.js keeps in step). A row opens its page. Claude works the same data from the chat on the left
// through scripts/hunt.py; every change, from either side, comes back as a "hunt" event.
// Loaded after autofill.js and before app.js: only definitions.
"use strict";

const H = {
  tab: "apps",           // "apps" | "picked" | "companies" | "platforms"
  data: null,            // GET /api/hunt: {applications, companies, states, platforms, tracker, career_ops}
  page: null,            // null (the table) | {kind: "company" | "app" | "platform", id}
  view: null,            // the open company's or application's page data
  show: "open",          // applications: "open" | "all"
  q: "",                 // the search box
  loading: null,
  editing: null,         // the booked thing being edited on a role's page (its id)
  notes: {},             // a timeline note typed but not added yet, per application: {text, on}; repaints keep it
};

const HUNT_TABS = { apps: "Progress", picked: "Matching roles", companies: "Companies", platforms: "Job sites" };
const HSTATES = { saved: "Want to apply", applied: "Applied", assessment: "Tests", interview: "Interviewing", offer: "Offer",
  hired: "Hired", rejected: "Not successful", withdrawn: "Withdrawn", closed: "Posting closed" };
const HCHANNELS = { site: "Its own site", platform: "A platform", referral: "Referral", other: "Other" };
const huntState = (id) => t(HSTATES[id] || id || "—");
// an application's status as a mark: a ring that fills as the application gets further, then a tick, a cross or a bar
const HMARKS = {
  saved: '<circle cx="8" cy="8" r="6" stroke-dasharray="2.2 2.2"/>',
  applied: '<circle cx="8" cy="8" r="6"/><path d="M8 8V4.5A3.5 3.5 0 0 1 11.5 8z" fill="currentColor" stroke="none"/>',
  assessment: '<circle cx="8" cy="8" r="6"/><path d="M8 4.5a3.5 3.5 0 0 1 0 7z" fill="currentColor" stroke="none"/>',
  interview: '<circle cx="8" cy="8" r="6"/><path d="M8 8V4.5A3.5 3.5 0 1 1 4.5 8z" fill="currentColor" stroke="none"/>',
  offer: '<circle cx="8" cy="8" r="7" fill="currentColor" stroke="none"/><path d="M5.2 8.2l1.9 1.9 3.7-3.9" stroke="var(--panel)" stroke-width="1.6"/>',
  rejected: '<circle cx="8" cy="8" r="7" fill="currentColor" stroke="none"/><path d="M5.8 5.8l4.4 4.4M10.2 5.8l-4.4 4.4" stroke="var(--panel)" stroke-width="1.5"/>',
  withdrawn: '<circle cx="8" cy="8" r="6"/><path d="M5.5 8h5"/>',
};
HMARKS.hired = HMARKS.offer;
HMARKS.closed = HMARKS.withdrawn;
function huntMark(id) {
  const el = h("span", { class: "st-mark", "aria-hidden": "true" });
  el.innerHTML = `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round">${HMARKS[id] || HMARKS.saved}</svg>`;
  return el;
}
const hChip = (id) => h("span", { class: "state-chip s-" + (id || "unknown"), "aria-label": huntState(id) }, huntMark(id), h("span", { class: "st-label" }, huntState(id)));
// by id, from an index built once per load of the data: a search through 5,000 companies for each application's
// cells took most of a repaint (2026-11-13)
const HUNT_BY_ID = new WeakMap();   // the companies' list -> Map(id -> company); a list replaced is indexed anew
function huntCompany(id) {
  const cs = H.data && H.data.companies;
  if (!cs) return null;
  let m = HUNT_BY_ID.get(cs);
  if (!m || m.size !== cs.length) { m = new Map(cs.map((c) => [c.id, c])); HUNT_BY_ID.set(cs, m); }
  return m.get(id) || null;
}
const platformName = (id) => ((F.sites || []).find((s) => s.id === id) || {}).name || SITE_NAMES[id] || id || "";
const OPEN_STATES = ["saved", "applied", "assessment", "interview"];
const huntOpen = (a) => OPEN_STATES.includes(a.status);
const epochOf = (at) => { const d = new Date(at); return isNaN(d) ? 0 : d.getTime() / 1000; };
const huntWhen = (at) => (at ? relTime(epochOf(at)) : "");

function channelText(a) {
  if (a.channel === "platform") return a.platform ? t("via {platform}", { platform: platformName(a.platform) }) : t("A platform");
  if (a.channel === "site" && a.order) return t("Own site · choice {n}", { n: a.order });
  return t(HCHANNELS[a.channel] || a.channel || "");
}

// a send's note in the ledger is "SUB-002 v3 · where": the subset by its name
function sentNote(note) {
  const m = /^(\S+) v(\d+)(.*)$/s.exec(note || "");
  return m ? sentText({ subset: m[1], n: m[2] }) + m[3] : note || "";
}

// the applications that got version n of a subset, oldest send first (null while the tracker hasn't loaded)
function sentWith(subsetId, n) {
  if (!H.data) {   // not loaded yet: loadHunt paints the page when it has come
    if (!H.loading) loadHunt({ quiet: true });
    return null;
  }
  const out = [];
  for (const a of H.data.applications) {
    const s = (a.sent || []).find((x) => x.subset === subsetId && Number(x.n) === Number(n));
    if (s) out.push({ a, at: s.at });
  }
  return out.sort((x, y) => (x.at || "").localeCompare(y.at || ""));
}

// one role a version went to, opened in Applying
function sentRoleChip(a) {
  const c = huntCompany(a.company) || {};
  return h("button", { type: "button", class: "role-chip s-" + a.status, title: huntState(a.status),
    onclick: async () => { if (W.ws !== "fill") setWorkspace("fill"); await openHunt("app", a.id); } },
  huntMark(a.status), h("span", { class: "rc-name" }, (c.name ? c.name + " / " : "") + a.role));
}

function sentText(s) {
  if (!s) return "";
  const v = subsets().find((x) => x.id === s.subset);
  return `${subsetName(v) || s.subset} · v${vName(s.subset, s.n)}`;
}

// ================================================================ data
async function loadHunt({ quiet = false } = {}) {
  if (H.loading) { H.again = true; return H.loading; }
  const paint = () => {
    if (W.ws === "fill" && dbvBusy()) DBV.pending = true;   // an open cell editor or view panel: after it closes
    else if (W.ws === "fill") paintFill();
    // the versions page says which roles each went to: painted from an answer older than a send, it never showed it
    if (H.data && ui.sel.kind === "versions") paintEditor({ keepScroll: true });
  };
  let changed = !H.data;   // nothing new (the same answer, the same views, no page open): nothing drawn anew
  H.loading = (async () => {
    try {
      do {
        H.again = false;
        const views = DBV.tables && !H.viewsStale ? null : loadViews();
        const [data] = await Promise.all([huntFetch(), views]);
        const now = data !== H.data || !!views || !!(H.page && H.page.kind !== "platform");
        changed = changed || now;
        H.data = data; H.viewsStale = false; H.error = "";
        if (H.page && H.page.kind !== "platform") await loadHuntPage({ quiet: true });
        // each answer is shown as it comes: a scan says "changed" every few seconds, and painting only once the
        // changes stopped left the table at "Loading…" for the whole scan (2026-11-12)
        if (H.again && now) paint();
      } while (H.again);
      scanDone();
      readDone();
      pickedAhead();
      if (!H.autoScan) { H.autoScan = true; api("POST", "/api/hunt/scan", { auto: true }).catch(() => {}); }
    } catch (e) { changed = true; H.error = e.message; if (!quiet && H.data) toast(e.message); }   // no data yet: the page says so
    finally { H.loading = null; }
    if (changed) paint();
  })();
  return H.loading;
}

// the overview, asked with the fingerprint of the one in hand: unchanged, the server answers with nothing (304) and
// the one in hand stays, the very same object (the tables kept for going back stay good)
async function huntFetch() {
  const saves = [...CELL_SAVES];   // asked for before these were saved: the answer may not have them yet
  const r = (!H.data && await early("/api/hunt")) || await fetch("/api/hunt", { headers: H.data && H.etag ? { "If-None-Match": H.etag } : {} });
  if (r.status === 304 && H.data) return H.data;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(data.error || r.statusText), { status: r.status, data: data.data });
  H.etag = r.headers.get("ETag");
  for (const s of new Set([...saves, ...CELL_SAVES])) if (!s.failed) { layCell(data, s); H.etag = null; }
  return data;
}

async function loadHuntPage({ quiet = false } = {}) {
  const p = H.page;
  if (!p || p.kind === "platform") return;
  if (p.kind === "directory") { await loadDirectory({ again: true }); return; }
  try {
    H.view = await api("GET", p.kind === "company" ? `/api/hunt/companies/${encodeURIComponent(p.id)}` : `/api/hunt/apps/${encodeURIComponent(p.id)}`);
  } catch (e) {
    if (!quiet) toast(e.message);
    H.page = null; H.view = null;   // it is gone (deleted here or elsewhere): back to the table
    storeHunt();
  }
}

// the server asks how a logo looks before it keeps it (jobhunt/api.py `inspect`): drawn at 128 px on a transparent
// canvas, the share of it that shows on a white page; and the drawing on white, as a png for Claude to look at
async function checkLogo({ token, url }) {
  let stats;
  try {
    const img = new Image();
    await new Promise((ok, no) => { img.onload = ok; img.onerror = no; img.src = url; });
    const w = img.naturalWidth, ht = img.naturalHeight, S = 128;
    const k = w && ht ? Math.min(S / w, S / ht) : 1, dw = w && ht ? w * k : S, dh = w && ht ? ht * k : S;
    const cv = document.createElement("canvas"); cv.width = cv.height = S;
    const g = cv.getContext("2d");
    g.drawImage(img, (S - dw) / 2, (S - dh) / 2, dw, dh);
    const px = g.getImageData(0, 0, S, S).data;
    let shows = 0, top = 0;
    const tones = new Map();   // colours, roughly, of what shows: one colour all over is a block with no mark
    for (let i = 0; i < px.length; i += 4) {
      const a = px[i + 3] / 255;   // the pixel over white
      const r = 255 + (px[i] - 255) * a, gr = 255 + (px[i + 1] - 255) * a, b = 255 + (px[i + 2] - 255) * a;
      if (Math.min(r, gr, b) >= 235) continue;
      shows++;
      const k = (r >> 4) * 256 + (gr >> 4) * 16 + (b >> 4), n = (tones.get(k) || 0) + 1;
      tones.set(k, n); if (n > top) top = n;
    }
    const out = document.createElement("canvas"); out.width = out.height = 256;
    const o = out.getContext("2d");
    o.fillStyle = "#fff"; o.fillRect(0, 0, 256, 256);
    o.drawImage(img, (256 - dw * 2) / 2, (256 - dh * 2) / 2, dw * 2, dh * 2);
    stats = { width: w, height: ht, visible: shows / (S * S), plain: shows > 0.9 * S * S && top > 0.97 * shows, png: out.toDataURL("image/png") };
  } catch (e) { stats = { error: true }; }
  api("POST", url, stats).catch(() => {});
}

function listenHunt(es) {
  es.addEventListener("facts", () => loadFacts());
  es.addEventListener("materials", () => { if (MT.data) loadMaterials(); });
  // the entries a document can prove are the resume's: read again while the page shows them, else when it opens
  es.addEventListener("file", () => { if (!MT.data) return; if (W.ws === "resume" && ui.sel.kind === "materials") loadMaterials(); else MT.stale = true; });
  loadFacts();
  es.addEventListener("logo-check", (m) => checkLogo(JSON.parse(m.data)));
  // how far a scan has got: only its block is repainted, nothing reloaded
  es.addEventListener("scan-progress", (m) => {
    for (const [cid, p] of Object.entries(JSON.parse(m.data || "{}"))) {
      if (p) H.progress[cid] = p; else delete H.progress[cid];
    }
    repaintScanProgress();
  });
  if (!H.ticking) H.ticking = setInterval(tickScanTimes, 1000);
  es.addEventListener("hunt", (m) => {
    const d = JSON.parse(m.data || "{}");
    if (d.versions && typeof refresh === "function") refresh();   // a send kept a version of a subset
    // another window arranged a table: not the echo of this one's own save, nor while it has one waiting
    if (d.views && !Object.keys(DBV.timers).length && Date.now() - DBV.saved > 2000) H.viewsStale = true;
    loadHunt({ quiet: true });
    factsAfterHunt();
    // a company's 网申 profile takes its name, address and subset from the company: a change there is its copy's
    if ((F.sites || []).some((s) => s.kind === "company")) {
      api("GET", "/api/autofill").then((r) => {
        F.sites = r.sites; F.presets = r.presets;
        if (H.page && H.page.kind === "platform" && fillSite().kind === "company") loadFillSite(F.site, { quiet: true });
        else if (H.page && H.page.kind === "platform" && !F.sites.some((s) => s.id === H.page.id)) fillSitesChanged();
      }).catch(() => {});
    }
  });
}

function storeHunt() {
  store("hunt-tab", H.tab);
  store("hunt-page", H.page ? JSON.stringify(H.page) : null);
}

function restoreHunt() {
  const tab = store("hunt-tab");
  if (tab in HUNT_TABS) H.tab = tab;
  try { const p = JSON.parse(store("hunt-page") || "null"); if (p && p.kind && p.id) H.page = p; } catch (e) { /* none */ }
  if (H.page && H.page.kind === "platform") F.site = H.page.id;
}

async function setHuntTab(tab) {
  await flushTyping();
  H.tab = tab; H.page = null; H.view = null;
  storeHunt();
  huntGo(paintFill);
  renderWsTools();
  welcomeAgain();
}

// an empty chat's suggestions, and the line above the composer, follow what the page shows
function welcomeAgain() { if (!ui.chat.messages.length && !ui.chat.running) renderChat(); renderComposerState(); }

async function openHunt(kind, id, { tab = null } = {}) {
  await flushTyping();
  if (kind === "platform") {
    // a company's 网申 profile is part of the company: opened from its company it sits under Companies (and goes back
    // there); opened from the Job sites table it stays there
    const s = (F.sites || []).find((x) => x.id === id);
    H.tab = tab || (s && s.kind === "company" ? "companies" : "platforms"); H.page = { kind, id }; H.view = null;
    storeHunt();
    if (F.site !== id) { F.site = id; store("fill-site", id); F.open = {}; }
    paintFill();
    await loadFillSite(id);
    renderWsTools();
    welcomeAgain();
    return;
  }
  H.tab = kind === "company" || kind === "directory" ? "companies" : "apps";
  H.page = { kind, id }; H.view = null; H.editing = null; H.adding = null;
  storeHunt();
  huntGo(paintFill);
  await loadHuntPage();
  huntGo(paintFill);
  welcomeAgain();
}

// the workspace: a platform's own page is autofill.js's; everything else is here
function paintFill() {
  repaintKeeping($("#fillspace"), () => {
    // before the sites have loaded (a restart) the page waits for them: dropped then, a platform's page open at the
    // restart came back as the table (2026-11-12)
    if ((H.tab === "platforms" || H.tab === "companies") && H.page && H.page.kind === "platform" && (!F.sites || F.sites.some((s) => s.id === H.page.id))) {
      if (!F.sites && !F.error) loadFill();
      paintPlatform();
      return;
    }
    if (H.page && H.page.kind === "platform") { H.page = null; storeHunt(); }
    paintHunt();
  });
}

function huntBar() {
  const d = H.data;
  const n = { apps: d ? d.applications.length : null, picked: d && anyTracks() ? d.companies.reduce((k, c) => k + ((c.postings || {}).matching || 0), 0) : null,
    companies: d ? d.companies.length : null, platforms: F.sites ? F.sites.length : null };
  return h("div", { class: "hunt-bar" + (H.page ? " is-page" : "") },
    h("div", { class: "hunt-tabs", role: "tablist", "aria-label": t("Applying") }, Object.entries(HUNT_TABS).map(([id, label]) =>
      h("button", { type: "button", role: "tab", class: "hunt-tab" + (H.tab === id ? " on" : ""), "data-tab": id, "aria-selected": String(H.tab === id),
        onclick: () => setHuntTab(id) }, t(label), n[id] != null && h("span", { class: "n" }, num(n[id]))))));
}

function paintHunt() {
  const el = $("#fillspace");
  if (el) repaintKeeping(el, () => paintHuntNow(el));
}
// A table left for another tab, workspace or page is kept as it was drawn and put back when it is gone back to, as
// long as nothing it shows has changed since: drawing it anew took a fifth of a second for a few hundred companies and more
// for 5,000 (2026-11-13: every switch of workspace or table lagged by some tenths of a second). Going somewhere (huntGo) changes only
// what is shown; any other repaint is a change, and every kept table is drawn anew the next time it is shown.
const HUNT_KEPT = new Map();   // pageKey -> {sc, stamp}
let HUNT_EPOCH = 0, HUNT_GOING = false;
function huntGo(paint) { HUNT_GOING = true; try { paint(); } finally { HUNT_GOING = false; } }
// the platforms come in on their own, often with nothing new in them: only their own table goes by them
// the interviews too: the progress table shows each application's preparation (web/interview.js ivPrepCell). Not the
// applicant details (FX.data): no table shows them, and read after a table was drawn they had it drawn again for nothing
const huntStamp = () => [H.data, H.q, DBV.tables, I18N.lang, HUNT_EPOCH, dbvLastPane, H.tab === "platforms" ? F.sites : null, IV.data];
const sameStamp = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

// a form being filled in stays the very form it was when the page is drawn anew under it (a scan's news, the list read
// again): built anew, it lost the date picked in it and the text of every box but the one with the cursor (2026-12-22)
function keepOpenForms(old, sc) {
  let focus = null;
  const mark = (f) => f.className + "|" + (f.dataset.id || (f.closest("li[data-n]") || { dataset: {} }).dataset.n || "");
  const now = [...sc.querySelectorAll(".tl-edit, .bk-edit, .bk-new")];
  for (const f of old.querySelectorAll(".tl-edit, .bk-edit, .bk-new")) {
    // a new one: only once something is filled in it; else it is drawn anew, with the round that comes next now
    if (f.matches(".bk-new") && !(f.dataset.typed || [...f.querySelectorAll(".pick-field")].some((x) => x.value))) {
      const anew = now.find((x) => x.matches(".bk-new"));
      if (anew && f.contains(document.activeElement)) focus = anew.querySelector(".bk-title");
      continue;
    }
    const spot = now.find((x) => mark(x) === mark(f));
    if (!spot) continue;
    if (f.contains(document.activeElement)) focus = document.activeElement;
    spot.replaceWith(f);
  }
  return focus;
}
function paintHuntNow(el) {
  const old = el.querySelector(".hunt-scroll");
  const key = pageKey();
  if (!HUNT_GOING) { HUNT_EPOCH++; HUNT_KEPT.clear(); }
  else if (old && old.dataset.page === key && old._stamp && sameStamp(old._stamp, huntStamp()) && el.querySelector(".hunt-bar")) {
    el.querySelector(".hunt-bar").replaceWith(huntBar());   // already showing it: only the tabs' counts
    return;
  }
  const kept = HUNT_GOING && HUNT_KEPT.get(key);
  if (HUNT_GOING && old && old._stamp && old.dataset.page !== key && sameStamp(old._stamp, huntStamp())) {   // the table being left: kept for going back
    HUNT_SCROLL[old.dataset.page] = old.scrollTop;
    HUNT_KEPT.set(old.dataset.page, { sc: old, stamp: old._stamp });
  }
  if (kept && sameStamp(kept.stamp, huntStamp())) {
    el.replaceChildren(huntBar(), kept.sc);
    kept.sc.scrollTop = HUNT_SCROLL[key] || 0;   // a box taken off the page forgets how far it was scrolled
    dbvKeepX(kept.sc);
    dbvLazy(kept.sc);
    return;
  }
  // a table left for a page keeps where it was, read now: its last scroll event may not have come yet
  if (old && old.dataset.page !== key && old.dataset.page.startsWith("table:") && H.data) HUNT_SCROLL[old.dataset.page] = old.scrollTop;
  // a table remembers where it was read to: back from a company's page, it opens there again (a page opens at its top)
  const scroll = old && old.dataset.page === key ? old.scrollTop : key.startsWith("table:") ? HUNT_SCROLL[key] || 0 : 0;
  // folds the user opened on this page stay open when it is drawn anew (a scan's news, the view coming back from
  // the server): "View the evidence" closed under the reader as it came (CI, 2026-12-02)
  const opened = old && old.dataset.page === key ? openFolds(old) : null;
  let body;
  if (!H.data) body = H.error ? loadFailed(H.error, () => loadHunt()) : h("div", { class: "muted" }, t("Loading…"));
  else if (H.page && H.page.kind === "company") body = H.view && H.view.company ? companyPage(H.view) : h("div", { class: "muted" }, t("Loading…"));
  else if (H.page && H.page.kind === "app") body = H.view && H.view.application ? appPage(H.view) : h("div", { class: "muted" }, t("Loading…"));
  else if (H.page && H.page.kind === "directory") body = directoryPage();
  else body = H.tab === "companies" ? companiesTable() : H.tab === "platforms" ? platformsTable() : H.tab === "picked" ? pickedPage()
 : appsTable();
  const sc = h("div", { class: "hunt-scroll", "data-page": key }, h("div", { class: "hunt-wrap" + (H.page ? " is-page" : "") }, body));
  if (key.startsWith("table:") && H.data) { sc._stamp = huntStamp(); directoryAhead(); }
  reopenFolds(sc, opened);
  const refocus = old && old.dataset.page === key ? keepOpenForms(old, sc) : null;
  el.replaceChildren(huntBar(), sc);
  if (refocus) refocus.focus({ preventScroll: true });
  dbvLazy(sc);           // the rows where it was read to drawn first, so the scroll below lands on them
  sc.scrollTop = scroll;
  dbvLazy(sc);
  if (sc.scrollTop !== scroll) sc.scrollTop = scroll;   // the blocks drawn there were taller or shorter than guessed
  // only a loaded table's scrolling counts: "Loading…" is too short to hold the place and would forget it
  if (key.startsWith("table:") && H.data)
    sc.addEventListener("scroll", () => { if (sc.isConnected) HUNT_SCROLL[key] = sc.scrollTop; }, { passive: true });
  dbvKeepX(sc);
  for (const ta of el.querySelectorAll("textarea")) autosizeFull(ta);
}

// a search box filters as you type; with an IME (pinyin, kana), once the word is finished (ui.js repaintKeeping)
function searchBox(id, value, placeholder, set) {
  return clearable(h("input", { class: "hunt-search", type: "search", id, value, placeholder, spellcheck: "false", "aria-label": placeholder,
    oninput: (e) => { set(e.target.value); paintHunt(); } }));
}
const HUNT_SCROLL = {};   // pageKey → how far down a table was scrolled, for this window's life
const pageKey = () =>(H.page ? H.page.kind + ":" + H.page.id : "table:" + H.tab);

// ================================================================ the tables
function tableTools(...right) {
  const search = searchBox("table-search", H.q, t("Search"), (v) => { H.q = v; });
  return h("div", { class: "hunt-tools" }, ...right, h("span", { class: "spacer" }), search);
}

const matches = (...texts) => { const q = H.q.trim().toLowerCase(); return !q || texts.some((x) => String(x || "").toLowerCase().includes(q)); };

function lastText(ev) {
  if (!ev) return "";
  if (ev.kind === "status") return `${huntState(ev.from)} → ${huntState(ev.to)}` + (ev.note ? ` · ${ev.note}` : "");
  if (ev.kind === "sent") return t("Went out: {what}", { what: sentNote(ev.note) });
  if (ev.kind === "created") return t("Added");
  return ev.note || "";
}

// ---- the tables are Notion-style database views (web/dbview.js; docs/JOB_HUNT.md, 2026-10-19) ----

// a change made in a table's cell: shown at once, then saved; the "hunt" event brings the saved row back. Until it
// is saved it is laid over every answer that comes in (one asked for before the save put the old value back for a
// second); refused, the old value comes back.
const CELL_SAVES = new Set();   // {list, id, fields, was, failed}
function layCell(data, s) {
  const row = data && (data[s.list] || []).find((x) => x.id === s.id);
  if (!row) return;
  s.was = Object.fromEntries(Object.keys(s.fields).map((k) => [k, row[k]]));
  // facts are sent point by point: the points not sent stay as they are (jobhunt/strength.py merge)
  Object.assign(row, s.fields, s.fields.facts ? { facts: { ...(row.facts || {}), ...s.fields.facts } } : {});
}
async function saveCell(list, row, fields, send) {
  const s = { list, id: row.id, fields, was: {}, failed: false };
  CELL_SAVES.add(s);
  layCell(H.data, s);
  paintHunt();
  try { await send(); }
  catch (e) {
    s.failed = true;
    toast(e.message);
    const now = H.data && H.data[list].find((x) => x.id === s.id);
    // the old values back, except where a later edit of the same field is on its way: that one falls back to them
    const later = [...CELL_SAVES].filter((x) => x !== s && x.list === list && x.id === s.id);
    for (const [k, v] of Object.entries(s.was)) {
      const next = later.find((x) => k in x.fields);
      if (next) next.was[k] = v; else if (now) now[k] = v;
    }
    H.etag = null;   // and the server's own row, whole
    if (dbvBusy()) DBV.pending = true; else paintHunt();
  }
  CELL_SAVES.delete(s);
  loadHunt({ quiet: true });
}
const cellApp = (a, fields) => saveCell("applications", a, fields, () => api("PUT", `/api/hunt/apps/${encodeURIComponent(a.id)}`, fields));
const cellStatus = (a, status) => saveCell("applications", a, { status },
  () => api("POST", `/api/hunt/apps/${encodeURIComponent(a.id)}/status`, { status }));   // a timeline event, as on the role's page
const cellCompany = (c, fields) => saveCell("companies", c, fields, () => api("PUT", `/api/hunt/companies/${encodeURIComponent(c.id)}`, fields));

const fitScore = (a) => (a.fit_ai ? a.fit_ai.score : a.fit ? (a.fit.real ?? a.fit.score) : null);
const rulesFitText = (f) => (f.real == null ? t("Coverage {n}%", { n: f.score }) : t("Mastery {n}%", { n: f.real }));

function appProps() {
  const d = H.data;
  const states = () => (d.states || []).map((s) => ({ value: s.id, label: huntState(s.id), cls: "s-" + s.id, mark: () => huntMark(s.id) }));
  const channels = () => Object.entries(HCHANNELS).map(([value, label]) => ({ value, label: t(label), cls: "s-plain" }));
  const co = (a) => huntCompany(a.company) || {};
  return [
    { key: "role", label: t("Role"), type: "title", width: 220, get: (a) => a.role },
    { key: "company", label: t("Company"), type: "relation", width: 170, group: true, get: (a) => co(a).name || "",
      render: (a) => h("button", { type: "button", class: "role-chip co-chip", onclick: () => openHunt("company", a.company) },
        companyLogo(co(a), "xs"), h("span", { class: "rc-name" }, co(a).name || "")) },
    // a status is read whole: the table squeezed to its pane still leaves room for the mark and the longest name (测评/笔试)
    { key: "status", label: t("Status"), type: "select", width: 140, min: 118, get: (a) => a.status, options: states, set: (a, v) => cellStatus(a, v) },
    // its track: the one the user put it in, else its title's; a dot when its description reads like another one
    { key: "track", label: t("Track"), type: "select", width: 170, get: (a) => trackOf(a),
      options: () => huntTracks().map((tr) => ({ value: tr.id, label: trackName(tr), cls: "s-plain" })),
      render: (a) => h("span", { class: "c-track" }, h("span", { class: "c-track-name" }, trackLabel(trackOf(a))),
        a.track_hint && h("span", { class: "c-track-hint", title: trackHintText(a), "aria-label": trackHintText(a) })),
      set: (a, v) => cellApp(a, { track: v }) },
    // the skills its description asks for (jobhunt/skills.py, no AI): one filter finds every role that asks for one
    { key: "skills", label: t("Skills"), type: "relation", width: 260, get: (a) => a.skills || [],
      render: (a) => h("span", { class: "trk-tags c-skills" }, cellSome((a.skills || []).map((x) => h("span", { class: "trk-tag" }, x)), 8)) },
    // the AI's score once it has read the role, else the rules' (its skills found in the resume); sorts as a number
    { key: "fit", label: t("Match score"), type: "text", width: 110, get: (a) => fitScore(a) ?? "", sort: fitScore,
      text: (a) => (a.fit_ai ? a.fit_ai.score + " AI" : a.fit ? rulesFitText(a.fit) : ""),
      render: (a) => (a.fit_ai ? h("span", { class: "c-fit" + (a.fit_ai.score >= 60 ? " hi" : a.fit_ai.score < 30 ? " lo" : ""), title: a.fit_ai.why || null },
        h("span", { class: "c-fit-n" }, String(a.fit_ai.score)), h("span", { class: "c-fit-by" }, "AI"))
        : a.fit ? h("span", { class: "c-fit rules" + ((a.fit.real ?? a.fit.score) >= 60 ? " hi" : (a.fit.real ?? a.fit.score) < 30 ? " lo" : ""),
          title: [fitLabel(a.fit),
            t("its skills found in “{name}”, no AI", { name: subsetName(subsets().find((x) => x.id === a.fit.subset)) || a.fit.subset }), ...masteryTip(a.fit)].join("\n") },
          h("span", { class: "c-fit-n" }, rulesFitText(a.fit))) : "") },
    { key: "url", label: t("Link"), type: "text", width: 200, get: (a) => a.url || "", set: (a, v) => cellApp(a, { url: v }),
      render: (a) => !/^https?:\/\//.test(a.url || "") ? h("span", { class: "c-muted" }, a.url || "") : h("a", { href: a.url, class: "c-link", title: a.url },
        a.url.replace(/^https?:\/\//, "")) },
    placesProp("places", t("Location"), (a, v) => cellApp(a, { places: v })),
    { key: "referral", label: t("Referral code"), type: "text", width: 130, get: (a) => a.referral || "", set: (a, v) => cellApp(a, { referral: v }) },
    { key: "channel", label: t("How"), type: "select", width: 150, min: 120, wrap: true, hidden: true, get: (a) => a.channel || "site", options: channels,
      render: (a) => h("span", { class: "c-muted" }, channelText(a)),
      set: (a, v) => cellApp(a, { channel: v, ...(v === "platform" && !a.platform && platformSites().length ? { platform: platformSites()[0].id } : {}) }) },
    { key: "sent", label: t("Resume sent"), type: "custom", width: 190, min: 130, get: (a) => (a.sent && a.sent.length ? sentText(a.sent[a.sent.length - 1]) : ""),
      render: (a) => h("span", { class: "c-muted c-resume" }, a.sent && a.sent.length ? sentText(a.sent[a.sent.length - 1]) : "", resumeButton(a)),
      edit: (td, a) => openSentPop(td, a) },
    // when anything last happened, and only when: what it was is the Status again most of the time ("Applied → Interview"
    // beside "Interview": the two columns could not be told apart, 2026-12-30). Not shown until asked for; the
    // role's page has the whole history. Its key was "last" (dbview.js OLD_KEYS)
    { key: "updated", label: t("Last updated"), type: "custom", width: 120, min: 90, hidden: true, get: (a) => (a.last ? a.last.at : ""),
      text: (a) => (a.last ? huntWhen(a.last.at) + " " + lastText(a.last) : ""),
      render: (a) => a.last ? h("span", { class: "c-muted", title: lastText(a.last) }, huntWhen(a.last.at)) : "" },
    // one cell for one thing to do: what and when together, sorted by when (an apply with no date, 招满即止, last)
    { key: "events", label: t("Next step"), type: "custom", width: 220, get: (a) => { const e = nextSteps(a)[0]; return e ? `${e.at || "~"} ${evTitle(e)}` : ""; },
      // a filter searches the cell as it reads, and the steps after the first ("+1 more")
      text: (a) => [(bookedCell(a) || {}).textContent, ...nextSteps(a).slice(1).map((e) => `${evTitle(e)} ${bookedWhenOf(e)}`)].join(" "),
      render: (a) => bookedCell(a), edit: (td, a) => openEvents(a) },
    // its interview's preparation (docs/INTERVIEW.md): how far it is, and the way there; sorted by the share prepared
    { key: "prep", label: t("Interview preparation"), type: "custom", width: 150, min: 110, get: (a) => { ivEnsure(); const v = ivPrepValue(a); return v < 0 ? "" : v; },
      text: (a) => (ivPrepCell(a) || {}).textContent || "",
      render: (a) => ivPrepCell(a) },
    { key: "note", label: t("Notes"), type: "text", width: 220, hidden: true, get: (a) => a.note || "", set: (a, v) => cellApp(a, { note: v }) },
    { key: "jd", label: t("JD"), type: "text", width: 260, hidden: true, get: (a) => a.jd || "", set: (a, v) => cellApp(a, { jd: v }) },
  ];
}

const APP_VIEWS = () => [
  { id: "v1", src: "Active", filters: [{ key: "status", op: "is", value: OPEN_STATES }] },
  { id: "v2", src: "All" },
  { id: "v3", src: "Board", layout: "board", group: "status" },
  { id: "v4", src: "Calendar", layout: "calendar" },
  { id: "v5", src: "Gantt", layout: "gantt" },
  { id: "v6", src: "Map", layout: "map" },
].map((v) => ({ ...v, name: t(v.src) }));

// ---- where a role is: cities, hybrid, remote with the region it is open to (docs/JOB_HUNT.md, 2026-10-21) ----
const PLACE_KINDS = { onsite: "On site", hybrid: "Hybrid", remote: "Remote" };
const PLACE_ICONS = { onsite: "pin", hybrid: "home", remote: "globe" };
// a place picked from the list (jobhunt/geo.py) is kept by its id and shown by its name in the interface's language
// (the server sends them: H.data.places); one the list doesn't know is shown as written
const PLACE_SEEN = {};
const placeInfo = (p) => (p && p.id && (((H.data && H.data.places) || {})[p.id] || PLACE_SEEN[p.id])) || null;
const placeName = (p) => (placeInfo(p) || {}).name || (p && p.area) || "";
const placeText = (p) => { const area = placeName(p); return p.kind === "remote" ? t("Remote · {area}", { area }) : p.kind === "hybrid" ? t("{area} · hybrid", { area }) : area; };
const placeKey = (p) => (p.kind || "onsite") + "|" + (p.id || p.area.replace(/\s+/g, "").toLowerCase());
function placeChip(p, remove) {
  const info = placeInfo(p);
  const tip = [t(PLACE_KINDS[p.kind || "onsite"]), info ? info.detail : t("Not in the list of places: kept as written")].filter(Boolean).join(" · ");
  return h("span", { class: "pl-chip k-" + (p.kind || "onsite") + (p.id ? "" : " pl-free"), title: tip }, icon(PLACE_ICONS[p.kind || "onsite"]), h("span", null, placeText(p)),
    remove && h("button", { type: "button", class: "pl-x", title: t("Remove"), "aria-label": t("Remove {what}", { what: placeText(p) }), onclick: remove }, icon("x")));
}

// a table's column of places: chips, edited over the cell and saved when the editor closes
function placesProp(key, label, save, extra = {}) {
  return { key, label, type: "custom", width: 180, wrap: true, get: (x) => (x.places || []).map(placeText),
    render: (x) => h("span", { class: "c-places" }, cellSome((x.places || []).map((p) => placeChip(p)), 6)),
    edit: (td, x) => {
      let next = null;
      const ed = placesEditor(x.places, (v) => { next = v; });
      openFloat(td, h("div", { class: "menu dbv-pop pl-pop" }, ed), { minWidth: Math.max(td.offsetWidth, 360), focus: ed.querySelector(".pl-input"),
        onClose: () => { if (next) save(x, next); dbvAfterClose(); } });
    }, ...extra };
}

// for the world maps: where each place is (the server looked them up: H.data.geo)
// a picked place is where the list puts it (or where the user pinned it, by its id); a written one, where the
// server found or the user pinned its words. `pin` is what pinning it again is saved under.
const placeAt = (p) => p.id ? placeInfo(p) : ((H.data && H.data.geo) || {})[p.area] || null;
const located = (places, kind = null) => (places || []).map((p) => {
  const at = p.kind === "remote" ? null : placeAt(p);
  return { area: placeName(p), pin: p.id || p.area, kind: kind || p.kind, lat: at && at.lat != null ? at.lat : null, lon: at && at.lon != null ? at.lon : null };
});
const appLocated = (a) => located(a.places);
function companyLocated(c) {
  const out = located(c.places);
  const [hq] = c.hq ? located([c.hq], "hq") : [];
  // its headquarters, when it isn't one of the places it hires in already
  if (hq && hq.lat != null && !out.some((p) => p.lat === hq.lat && p.lon === hq.lon)) out.push(hq);
  return out;
}
async function pinPlace(area, lat, lon) {
  try {
    await api("PUT", "/api/hunt/geo", { area, lat, lon });
    toast(t("“{area}” is on the map now", { area: placeName({ id: area, area }) }));
  } catch (e) { toast(e.message); }
  await loadHunt({ quiet: true });
}

// on a role's page and over a table's cell; change() gets the whole new list each time. Typing finds places in
// the list (jobhunt/geo.py), in the interface's language: picking one keeps it by its id, so it reads the same in
// every table and follows the window's language. What the list doesn't have is added as written (the last option)
// and looked up on OpenStreetMap by the server a moment later: found, it becomes a place like the others.
// `single`: one city, picked to replace the one there (a company's headquarters).
// `draft`: names the editor of a page, so a repaint keeps what is typed in it and the kind picked for it.
function placesEditor(list, change, { single = false, draft = null } = {}) {
  let cur = [...(list || [])];
  const was = draft && [...document.querySelectorAll(".pl-ed")].find((x) => x.dataset.of === draft);   // the one being replaced
  let kind = (was && was.dataset.kind) || "onsite";
  const wrap = h("div", { class: "pl-ed" + (single ? " single" : ""), "data-of": draft });
  const set = (next) => {
    const seen = new Set();
    cur = next.filter((p) => !seen.has(placeKey(p)) && seen.add(placeKey(p)));
    if (single) cur = cur.slice(-1);
    change(cur);
    paint();
    wrap.querySelector(".pl-input").focus();
  };
  const paint = () => {
    wrap.dataset.kind = kind;
    const input = h("input", { type: "text", class: "pl-input", "data-draft": draft, spellcheck: "false", autocomplete: "off", role: "combobox", "aria-expanded": "false",
      "aria-autocomplete": "list", "aria-label": kind === "remote" ? t("Region") : t("City"),
      placeholder: kind === "remote" ? t("Region: Chinese mainland, APAC, anywhere…") : t("City: Nanjing, Shanghai…") });
    const sugg = h("div", { class: "pl-sugg", role: "listbox", hidden: true });
    let found = [], active = 0, asked = 0, timer = 0;
    const pick = (o) => { PLACE_SEEN[o.id] = o; set([...cur, { kind, area: o.name, id: o.id }]); };
    // as written: several at once (南京、上海), each still found in the list by the server when it can be
    const asWritten = () => {
      const v = input.value.trim();
      if (!v) { toast(kind === "remote" ? t("Say which region a remote role is open to (不限 if anywhere)") : t("Say which city")); input.focus(); return; }
      const areas = kind === "remote" || single ? [v] : v.split(/\s*[,，、;；/]\s*/).filter(Boolean);
      set([...cur, ...areas.map((area) => ({ kind, area }))]);
    };
    const show = () => {
      const q = input.value.trim();
      const opts = [...found.map((o, i) => h("button", { type: "button", role: "option", tabindex: "-1", class: "lb-opt pl-opt" + (i === active ? " on" : ""),
        "aria-selected": String(i === active), onmousedown: (e) => e.preventDefault(), onclick: () => pick(o) },
        h("span", { class: "pl-oname" }, o.name), o.detail && h("span", { class: "pl-odetail" }, o.detail))),
        ...(q ? [h("button", { type: "button", role: "option", tabindex: "-1", class: "lb-opt pl-opt pl-asis" + (active === found.length ? " on" : ""),
          "aria-selected": String(active === found.length), onmousedown: (e) => e.preventDefault(), onclick: asWritten },
          icon("plus"), kind === "remote" ? h("span", null, t("Keep “{name}” as written", { name: q }))
            // a city the list doesn't have: the server looks it up on OpenStreetMap (its names in every language)
            : h("span", { class: "pl-asis-text" }, h("span", { class: "pl-oname" }, t("Add “{name}”", { name: q })),
              h("span", { class: "pl-odetail" }, t("Not in the list: looked up on OpenStreetMap"))))] : [])];
      sugg.replaceChildren(...opts);
      sugg.hidden = !opts.length;
      input.setAttribute("aria-expanded", String(!sugg.hidden));
    };
    const ask = async () => {
      timer = 0;
      const q = input.value.trim(), n = ++asked;
      if (!q) { found = []; active = 0; show(); return; }
      try {
        const r = await api("GET", `/api/hunt/places?q=${encodeURIComponent(q)}&kind=${kind}`);
        if (n !== asked) return;   // a later keystroke asked again
        const mine = new Set(cur.map(placeKey));
        found = (r.places || []).filter((o) => !mine.has(placeKey({ kind, id: o.id })));
      } catch (e) { found = []; }
      active = 0;
      show();
    };
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(ask, 120); });
    input.addEventListener("retyped", () => { clearTimeout(timer); timer = setTimeout(ask, 0); });
    input.addEventListener("keydown", (e) => {
      const n = sugg.hidden ? 0 : sugg.children.length;
      if (e.key === "ArrowDown" && n) { e.preventDefault(); active = (active + 1) % n; show(); }
      else if (e.key === "ArrowUp" && n) { e.preventDefault(); active = (active - 1 + n) % n; show(); }
      else if (e.key === "Escape" && n) { e.preventDefault(); e.stopPropagation(); sugg.hidden = true; input.setAttribute("aria-expanded", "false"); }
      else if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        if (timer && input.value.trim() && !n) { clearTimeout(timer); ask().then(() => { if (found.length) pick(found[0]); else asWritten(); }); return; }
        if (n && found[active]) pick(found[active]); else asWritten();
      }
    });
    input.addEventListener("blur", () => setTimeout(() => { if (!wrap.contains(document.activeElement)) { sugg.hidden = true; input.setAttribute("aria-expanded", "false"); } }, 120));
    // what the user's other roles and companies say, one click away (cities for on site and hybrid, regions for remote)
    const same = (k) => (kind === "remote") === (k === "remote");
    const mine = new Set(cur.filter((p) => p.kind === kind || single).map((p) => placeKey({ ...p, kind })));
    const rows = [...((H.data && H.data.applications) || []), ...((H.data && H.data.companies) || [])];
    const usedMap = new Map();
    for (const p of rows.flatMap((x) => (x.places || []).filter((q) => same(q.kind)))) {
      const k = placeKey({ ...p, kind });
      if (!mine.has(k) && !usedMap.has(k)) usedMap.set(k, p);
    }
    const used = [...usedMap.values()].slice(0, 14);
    wrap.replaceChildren(
      h("div", { class: "pl-list" }, cur.length ? cur.map((p, i) => placeChip(p, () => set(cur.filter((_, j) => j !== i))))
        : h("span", { class: "muted" }, t("Not filled in"))),
      h("div", { class: "pl-add" },
        !single && uiSeg(Object.entries(PLACE_KINDS).map(([value, label]) => ({ value, label: t(label) })), kind, (k) => { kind = k; paint(); wrap.querySelector(".pl-input").focus(); },
          { cls: "sm", label: t("Kind of place") }),
        h("div", { class: "pl-combo" }, input, sugg)),
      ...(used.length ? [h("div", { class: "bk-chips", role: "group", "aria-label": t("Common ones") }, used.map((p) =>
        h("button", { type: "button", class: "bk-chip", onclick: () => set([...cur, { kind, area: p.area, ...(p.id ? { id: p.id } : {}) }]) }, placeName(p))))] : []));
  };
  paint();
  return wrap;
}

// ---- what is booked for a role: tests, 一面, 二面… (docs/JOB_HUNT.md, 2026-10-21) ----
// the usual ones are built in (jobhunt/store.py BOOKED_KINDS): saved with no title, they read in the interface's
// language; offered as chips, with the user's own titles after them
const BOOKED_KINDS = { apply: "Apply by", test: "Written test", assessment: "Assessment", round1: "1st interview",
  round2: "2nd interview", round3: "3rd interview", hr: "HR interview", final: "Final interview" };
const CHIP_KINDS = ["test", "assessment", "round1", "round2", "round3", "hr", "final"];
const evTitle = (e) => e.title || (BOOKED_KINDS[e.kind] ? t(BOOKED_KINDS[e.kind]) : "");
const nowAt = () => { const d = new Date(); return `${dbvYmd(d)} ${dbvPad(d.getHours())}:${dbvPad(d.getMinutes())}`; };
const bookedPast = (e) => !!e.at && (e.at.length > 10 ? e.at : e.at + " 23:59") < nowAt();
// when a role is applied for by is its apply event (docs/JOB_HUNT.md, 2026-10-26): the date the posting gives, or
// 招满即止 when it says so; a role whose closing date isn't known has none
const applyEvent = (a) => (a.schedule || []).find((e) => e.kind === "apply") || null;
const rollingText = () => t("Rolling: until filled");
const bookedWhenOf = (e) => (e.at ? bookedWhen(e.at) : e.rolling ? rollingText() : t("Closing date not known"));
// what is still ahead for a role, soonest first: its apply event until it is applied to (even when late), then
// every round to come; an apply with no date (招满即止) comes last
function nextSteps(a) {
  const apply = a.status === "saved" ? applyEvent(a) : null;
  const ahead = (a.schedule || []).filter((e) => e.kind !== "apply" && e.at && !bookedPast(e));
  if (apply && apply.at) ahead.push(apply);
  ahead.sort((x, y) => x.at.localeCompare(y.at));
  return apply && !apply.at ? [...ahead, apply] : ahead;
}
function daysTo(at) { return Math.round((dbvDay(at.slice(0, 10)) - dbvDay(today())) / 864e5); }
async function openEvents(a) {   // the role's page, at its events
  await openHunt("app", a.id);
  if (!nextSteps(a).length) addToProgress("booked");   // nothing yet: the one thing to do there
  const box = $("#app-ahead");
  if (box) box.scrollIntoView({ block: "nearest" });
}

function bookedWhen(at, { weekday = true } = {}) {
  const d = dbvDay(at);
  const day = new Intl.DateTimeFormat(dbvLocale(), { month: "short", day: "numeric", ...(weekday ? { weekday: "short" } : {}),
    ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) }).format(d);
  return at.length > 10 ? `${day} ${at.slice(11, 16)}` : day;
}
function bookedCell(a) {
  const steps = nextSteps(a);
  const e = steps[0];
  if (!e) return "";
  const n = e.kind === "apply" && e.at ? daysTo(e.at) : null;   // how long is left to apply
  const left = n === null ? null : n < 0 ? t("{n} day late", { n: -n }, "{n} days late") : n === 0 ? t("Today") : t("{n} day left", { n }, "{n} days left");
  return h("span", { class: "c-booked" + (n !== null && n < 0 ? " late" : "") }, h("b", null, evTitle(e)), " ",
    h("span", { class: "c-when" }, bookedWhenOf(e)),
    left && h("span", { class: "c-left" }, left),
    steps.length > 1 && h("span", { class: "c-more" }, t("+{n} more", { n: steps.length - 1 })));
}
// for the calendar and the Gantt chart: from when it went in (or was added) to now, or to its last event once it is over
function appDated(a) {
  const co = (huntCompany(a.company) || {}).name || "";
  const start = a.applied || (a.created || "").slice(0, 10) || null;
  let end = huntOpen(a) ? today() : ((a.last && a.last.at) || a.updated || "").slice(0, 10) || start;
  if (start && end < start) end = start;
  const items = (a.schedule || []).filter((e) => e.at)
    .map((e) => ({ at: e.at, label: evTitle(e), sub: co, kind: e.kind === "apply" ? "deadline" : bookedPast(e) ? "past" : "event" }));
  return { start, end, cls: "s-" + a.status, items };
}

async function exportIcs(what) {
  try {
    const r = await api("POST", "/api/hunt/ics", { ...what, open: true });
    const file = r.path.split(/[\\/]/).pop();
    toast(t("Opened {file} in your calendar app", { file }), { ms: 7000, action: { label: t("Open folder"), fn: () => api("POST", "/api/reveal", { path: r.path }) } });
  } catch (e) { toast(e.message); }
}

async function bookedCall(method, path, body) {
  const before = H.view && H.view.application;
  try {
    H.view = await api(method, path, body);
    H.editing = null;
    if (method === "POST") H.adding = null;
    paintHunt();
    loadHunt({ quiet: true });
    // booking a round moves the status forward (the server does it): say so, and offer it back
    const a = H.view.application;
    if (before && a && before.id === a.id && before.status !== a.status) {
      const was = before.status;
      toast(t("Status moved to {status}", { status: huntState(a.status) }), { ms: 7000, action: { label: t("Undo"), fn: () => setAppStatus(a, was) } });
    }
    return true;
  } catch (e) { toast(e.message); return false; }
}

// what comes next for a role in interviews (一面, then 二面…) or in tests (笔试): ready in the Add row, never booked by itself
const ROUNDS = ["round1", "round2", "round3", "final"];
function nextRound(a) {
  const had = new Set((a.schedule || []).map((e) => e.kind));
  const k = a.status === "interview" ? ROUNDS.find((x) => !had.has(x)) : a.status === "assessment" ? ["test", "assessment"].find((x) => !had.has(x)) : null;
  return k ? t(BOOKED_KINDS[k]) : "";
}

// ---- the Progress card on a role's page: what is ahead (soonest first), then what has happened (newest first) ----
// One card since 2026-12-30: Events and Progress were two, each with its own list and its own row to add to, though a
// round that is over is as much the role's history as "Applied". Each part adds its own: a dated thing, or a note.
function bookedForm(a, e) {   // `e`: the one being edited; none: a new one
  const base = `/api/hunt/apps/${encodeURIComponent(a.id)}/schedule`;
  const applyBy = t(BOOKED_KINDS.apply);
  const builtin = [...CHIP_KINDS.map((k) => t(BOOKED_KINDS[k])), ...(!e && !applyEvent(a) ? [applyBy] : [])];
  const used = [...new Set(((H.data && H.data.applications) || []).flatMap((x) => (x.schedule || []).filter((x) => !x.kind && x.title).map((x) => x.title)))];
  const titles = [...builtin, ...used.filter((x) => !builtin.includes(x))];
  const title = h("input", { type: "text", class: "bk-title", value: e ? evTitle(e) : nextRound(a), placeholder: t("What: 一面, 笔试…"), spellcheck: "false", "aria-label": t("What") });
  const isDue = () => (e ? e.kind === "apply" : builtin.includes(applyBy) && title.value.trim() === applyBy);
  const chips = !(e && e.kind === "apply") && h("div", { class: "bk-chips", role: "group", "aria-label": t("Common ones") }, titles.map((x) =>
    h("button", { type: "button", class: "bk-chip", onclick: () => { title.value = x; named(); title.focus(); } }, x)));
  // no date until one is picked: a date filled in for the user reads like a date someone said
  const day = pickerField("date", { cls: "bk-day", value: e ? e.at.slice(0, 10) : "", label: t("Date") });
  const time = pickerField("time", { cls: "bk-time", value: e && e.at.length > 10 ? e.at.slice(11, 16) : "", label: t("Time") });
  // applying: the date the posting gives, or 招满即止 when it says so
  let rolling = isDue() && !!(e && e.rolling);
  const roll = h("button", { type: "button", class: "dl-rolling" + (rolling ? " on" : ""), "aria-pressed": String(rolling), title: rollingText(),
    onclick: () => { rolling = !rolling; roll.classList.toggle("on", rolling); roll.setAttribute("aria-pressed", String(rolling)); if (rolling) { day.value = ""; time.value = ""; } } },
    t("No date (until filled)"));
  day.addEventListener("change", () => { if (day.value && rolling) roll.click(); });   // a date it closes on: not 招满即止
  const named = () => {   // the chip it is called by, and what only applying has
    if (chips) for (const c of chips.children) c.classList.toggle("on", c.textContent === title.value.trim());
    roll.hidden = !isDue();
    if (!isDue() && rolling) roll.click();
  };
  title.addEventListener("input", named);
  named();
  // digits only, in a plain box (no spinner arrows): how long it takes, in minutes
  const minutes = e && h("input", { type: "text", inputmode: "numeric", class: "bk-min", value: e.minutes || "", placeholder: "60", spellcheck: "false", autocomplete: "off", "aria-label": t("Minutes"),
    oninput: (ev) => { const d = ev.target.value.replace(/\D/g, "").slice(0, 4); if (d !== ev.target.value) ev.target.value = d; } });
  const where = e && h("input", { type: "text", class: "bk-where", value: e.where || "", placeholder: t("Where: a room, a meeting link…"), spellcheck: "false", "aria-label": t("Where") });
  const note = e && h("textarea", { rows: 2, class: "bk-note", placeholder: t("Notes: who, what to prepare…"), spellcheck: "false", "aria-label": t("Notes") }, e.note || "");
  const close = () => { if (e) H.editing = null; else H.adding = null; paintHunt(); };
  const save = () => {
    const f = { title: title.value.trim(), at: day.value ? day.value + (time.value ? " " + time.value : "") : "", ...(isDue() ? { rolling } : {}) };
    if (!f.title) { title.focus(); return; }
    // an apply already there may be left with no date (not known yet); a new one says its date, or that it has none
    if (!day.value && !(isDue() && (e || rolling))) { day.focus(); return; }
    if (e) bookedCall("PUT", `${base}/${encodeURIComponent(e.id)}`, { ...f, minutes: minutes.value || 0, where: where.value.trim(), note: note.value.trim() });
    else bookedCall("POST", base, { ...f, ...(isDue() ? { kind: "apply" } : {}) });
  };
  const typed = (ev) => { if (ev.type === "input" || ev.target.closest(".bk-chip")) ev.currentTarget.dataset.typed = "1"; };
  return h("div", { class: e ? "bk-edit" : "bk-new", "data-id": e && e.id, oninput: typed, onclick: typed, onkeydown: formKeys(save, close) }, chips,
    h("div", { class: "row bk-row" }, title, day, time, roll,
      e && !isDue() && h("label", { class: "bk-minl" }, minutes, h("span", { class: "muted" }, t("min")))),
    e && !isDue() && where, note,
    h("div", { class: "row" }, h("span", { class: "spacer" }),
      h("button", { class: "btn sm ghost", onclick: close }, t("Cancel")),
      h("button", { class: "btn sm primary", id: e ? null : "bk-add", onclick: save }, e ? t("Save") : t("Add"))));
}

// as in any editor: Esc puts it back, Ctrl+Enter saves, and Enter does in a box of one line
function formKeys(save, close) {
  return (ev) => {
    if (ev.isComposing || Float.cur) return;   // a picker open: its own Esc
    if (ev.key === "Escape") { ev.preventDefault(); close(); }
    else if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey || ev.target.matches("input[type=text]"))) { ev.preventDefault(); save(); }
  };
}

// one booked thing as a line of the time line: ahead, or over (`past`)
function bookedLine(a, e, past) {
  const url = `/api/hunt/apps/${encodeURIComponent(a.id)}/schedule/${encodeURIComponent(e.id)}`;
  const due = e.kind === "apply";
  const done = due && a.status !== "saved";   // applied to already: its closing date asks for nothing any more
  const n = e.at && !past && !done ? daysTo(e.at) : null;
  const left = n === null ? "" : n < 0 ? t("{n} day late", { n: -n }, "{n} days late") : n === 0 ? t("Today") : t("{n} day left", { n }, "{n} days left");
  const act = (label, ic, fn) => h("button", { class: "btn icon sm ghost", title: label, "aria-label": label, onclick: fn }, icon(ic));
  const editing = H.editing === e.id;
  return h("li", { class: "bk-item" + (past || done ? " past" : " ahead") + (due ? " is-due" : "") + (n !== null && n < 0 ? " late" : "") + (editing ? " editing" : ""), "data-id": e.id },
    h("span", { class: "tl-dot" }),
    editing ? bookedForm(a, e) : h("div", { class: "tl-body" },
      h("div", { class: "tl-head" }, h("b", null, evTitle(e)), h("span", { class: "bk-when" }, bookedWhenOf(e)), left && h("span", { class: "bk-left" }, left)),
      (e.minutes || e.where) && h("div", { class: "bk-more" }, [e.minutes ? t("{n} min", { n: e.minutes }) : "", e.where].filter(Boolean).join(" · ")),
      e.note && h("div", { class: "tl-note" }, e.note)),
    !editing && h("span", { class: "tl-acts" },
      e.at && act(t("Add to my calendar"), "calendar", () => exportIcs({ app: a.id, event: e.id })),
      act(t("Edit"), "pen", () => { H.editing = e.id; paintHunt(); }),
      act(t("Delete"), "trash", async () => {
        if (await modal({ title: t("Delete “{what}”?", { what: evTitle(e) }), message: bookedWhenOf(e), ok: t("Delete"), danger: true })) bookedCall("DELETE", url);
      })));
}

function noteForm(a) {
  // a repaint (a refresh from the server, Claude's edits) rebuilds these, so what is typed lives in H.notes, not only in the box
  const draft = H.notes[a.id] || (H.notes[a.id] = { text: "", on: today() });
  const save = () => addAppNote(a, note.value, when.value);
  const close = () => { H.adding = null; delete H.notes[a.id]; paintHunt(); };
  const note = h("textarea", { id: "app-note-new", "data-draft": "note:" + a.id, rows: 2, placeholder: t("What happened? e.g. 笔试已交"), spellcheck: "false", "aria-label": t("Add a note"),
    oninput: (e) => { draft.text = e.target.value; add.disabled = !draft.text.trim(); } }, draft.text);
  // nothing to add yet: the button says so by being off, never a click that does nothing
  const add = h("button", { class: "btn sm primary", id: "app-note-add", disabled: !draft.text.trim(), onclick: save }, t("Add"));
  const when = pickerField("date", { id: "app-note-on", value: draft.on, label: t("When") });
  when.addEventListener("change", () => { draft.on = when.value; });
  return h("div", { class: "tl-new", onkeydown: formKeys(save, close) }, note,
    h("div", { class: "row" }, when, h("span", { class: "spacer" }), h("button", { class: "btn sm ghost", onclick: close }, t("Cancel")), add));
}

function addToProgress(what) {   // its form opens with the caret in it
  H.adding = what;
  paintHunt();
  const box = document.querySelector(what === "note" ? "#app-note-new" : ".bk-new .bk-title");
  if (box) box.focus();
}

function progressCard(a, events) {
  const list = a.schedule || [];
  const applied = a.status !== "saved";
  const over = (e) => (e.kind === "apply" ? applied && bookedPast(e) : bookedPast(e));
  // what is ahead, soonest first; the apply of a role applied to already has nothing left to do: after the rest
  const rank = (e) => (e.kind === "apply" && applied ? "1" : "0") + (e.at || "~");
  const ahead = list.filter((e) => !over(e)).sort((x, y) => rank(x).localeCompare(rank(y)));
  const add = (what, label) => h("button", { class: "btn sm ghost", id: what === "note" ? "app-add-note" : "app-add-booked", "aria-expanded": String(H.adding === what),
    onclick: () => addToProgress(what) }, icon("plus"), label);
  return card(t("Progress"), a.applied ? t("applied {date}", { date: a.applied }) : t("not applied yet"), [
    h("section", { class: "pg-part", id: "app-ahead" },
      h("div", { class: "pg-head" }, h("h4", null, t("Upcoming")), h("span", { class: "spacer" }),
        list.some((e) => e.at) && h("button", { class: "btn icon sm ghost", id: "app-ics", title: t("Add all to my calendar"), "aria-label": t("Add all to my calendar"),
          onclick: () => exportIcs({ app: a.id }) }, icon("calendar")),
        add("booked", t("Add to schedule"))),
      H.adding === "booked" && bookedForm(a, null),
      ahead.length ? h("ol", { class: "timeline bk-list" }, ahead.map((e) => bookedLine(a, e, false)))
        : H.adding !== "booked" && h("p", { class: "pg-none" }, t("Nothing scheduled"))),
    h("section", { class: "pg-part", id: "app-past" },
      h("div", { class: "pg-head" }, h("h4", null, t("History")), h("span", { class: "spacer" }), add("note", t("Add a note"))),
      H.adding === "note" && noteForm(a),
      timeline(events, [a], list.filter(over).map((e) => ({ at: e.at, line: () => bookedLine(a, e, true) })))),
  ], { fold: "app-progress" });
}

function appsTable() {
  const d = H.data;
  const names = Object.fromEntries(d.companies.map((c) => [c.id, c.name]));
  const all = [...d.applications].sort((a, b) => (names[a.company] || "").localeCompare(names[b.company] || "") || (a.order || 0) - (b.order || 0));
  const shown = all.filter((a) => matches(names[a.company], a.role, a.note, a.jd, ...(a.schedule || []).map(evTitle), ...(a.places || []).map(placeText)));
  return [
    h("div", { class: "hunt-head" }, h("h1", null, t(HUNT_TABS.apps)),
      h("p", null, t("Every role you apply for, wherever it goes in. Tell the AI on the left what happened (“Xinghe 一面过了”), or change it here."))),
    tableTools(
      h("button", { class: "btn sm primary", id: "hunt-new-app", onclick: () => newApplication() }, icon("plus"), t("Add an application")),
      linkButton(),
      h("button", { class: "btn sm", id: "hunt-ics", title: t("Every interview, test and deadline as an .ics file, opened in your calendar app (Outlook…)"),
        disabled: !d.applications.some((a) => (a.schedule || []).some((e) => e.at)), onclick: () => exportIcs({}) }, icon("calendar"), t("Add to my calendar"))),
    dbView({ table: "apps", props: appProps(), rows: shown, rowId: (a) => a.id, open: (a) => openHunt("app", a.id), defaults: APP_VIEWS(), repaint: paintHunt,
      rowMenu: appRowMenu,
      dated: appDated, located: appLocated, pin: pinPlace, sub: (a) => (huntCompany(a.company) || {}).name || "",
      empty: !d.applications.length
        ? h("div", null, h("div", { class: "t" }, t("No applications yet")),
          h("p", null, t("Add one here, or a company with the roles you apply for on its own site (网申).")))
        : t("Nothing matches") }),
  ];
}

// a row's right-click menu in the applications table (dbview.js dbvRowMenu adds Open): short, as in Notion, so
// Delete is always in sight; the status is changed in its own cell
function appRowMenu(a) {
  return [
    { label: t("Prepare for the interview"), icon: "chat", onClick: () => prepareInterview(a) },
    a.url && { label: t("Open the role's page"), icon: "external", onClick: () => openInBrowser(a.url) },
    a.url && { label: t("Copy link"), icon: "link", onClick: () => copyText(a.url) },
    "sep",
    { label: t("Delete this application"), icon: "trash", danger: true, onClick: () => deleteApp(a) },
  ];
}

// the resume a role goes out with (its own subset, else its company's), open in Resume
const roleSubset = (a) => a.subset || (huntCompany(a.company) || {}).subset || null;
function resumeButton(a) {
  const id = roleSubset(a);
  if (!id || !subsets().some((x) => x.id === id)) return null;
  return h("button", { class: "btn sm ghost hunt-resume", title: t("Open “{name}” in Resume", { name: subsetName(subsets().find((x) => x.id === id)) }),
    onclick: () => previewSubset(id) }, icon("file"), t("Resume"));
}

// the Resume sent cell, edited where it is: which subset, which version of it (as it is now, or one kept before:
// sent before it was marked here), Mark as sent, and what went out so far. Nothing is saved until Mark as sent.
function openSentPop(td, a) {
  const c = huntCompany(a.company) || {};
  const choices = subsets().filter((x) => x.id !== ALL);
  const pick = { subset: choices.some((x) => x.id === roleSubset(a)) ? roleSubset(a) : null, n: 0 };   // n 0: as it is now
  const vers = {};   // subset id -> its versions, newest first (null while they load)
  const panel = h("div", { class: "menu dbv-pop sentpop", role: "dialog", "aria-label": t("Resume sent") });
  const load = async (id) => {
    if (!id || id in vers) return;
    vers[id] = null;
    try { vers[id] = (await api("GET", versionsUrl(id))).versions || []; }
    catch (e) { vers[id] = []; }
    if (panel.isConnected) paint();
  };
  const opt = (on, label, { hint = "", desc = "", onClick } = {}) => h("button", { type: "button", class: "lb-opt" + (on ? " on" : ""),
    "aria-pressed": String(on), onclick: onClick },
  h("span", { class: "lb-check" }, on ? icon("check") : null),
  h("span", { class: "lb-main" }, h("span", { class: "lb-label" }, label), desc && h("span", { class: "lb-desc" }, desc)),
  hint && h("span", { class: "lb-hint" }, hint));
  const send = async () => {
    const label = subsetName(choices.find((x) => x.id === pick.subset)) || pick.subset;
    try {
      const r = await api("POST", `/api/hunt/apps/${encodeURIComponent(a.id)}/sent`, { subset: pick.subset, ...(pick.n ? { n: pick.n } : {}) });
      applyState(r);
      closeFloat();
      toast(t("Sent with “{name}” v{n}", { name: label, n: r.name || r.n }));
    } catch (e) { toast(e.message, { ms: 9000 }); }
    loadHunt({ quiet: true });
  };
  const paint = () => {
    const st = (pick.subset && versionStatus(pick.subset)) || {};
    const vs = pick.subset ? vers[pick.subset] : [];
    const now = !pick.subset ? "" : st.sent_same ? t("Same as v{n}", { n: vName(pick.subset, st.sent_same) }) : t("kept as v{n}", { n: vNext(pick.subset) });
    panel.replaceChildren(...[
      h("div", { class: "sentpop-head" }, h("b", null, t("Resume sent")), h("span", { class: "muted" }, [c.name, a.role].filter(Boolean).join(" / "))),
      h("div", { class: "lb-group" }, t("Resume")),
      choices.length ? h("div", { class: "sentpop-list", id: "sentpop-subsets" }, choices.map((x) => opt(pick.subset === x.id, subsetName(x), {
        hint: x.id === c.subset ? t("the company's") : "", onClick: () => { pick.subset = x.id; pick.n = 0; paint(); load(x.id); } })))
        : h("p", { class: "muted sentpop-p" }, t("No subsets yet: make one in Resume first.")),
      pick.subset && h("div", { class: "lb-group" }, t("Version")),
      pick.subset && h("div", { class: "sentpop-list", id: "sentpop-versions" },
        opt(pick.n === 0, t("As it is now"), { hint: now, onClick: () => { pick.n = 0; paint(); } }),
        vs == null ? h("div", { class: "muted sentpop-p" }, h("span", { class: "spin" }), t("Loading…"))
          : vs.map((v) => opt(pick.n === v.n, `v${v.name || v.n}`, { hint: fmtWhen(v.at), desc: v.note || "", onClick: () => { pick.n = v.n; paint(); } }))),
      (a.sent || []).length > 0 && h("div", { class: "lb-group" }, t("Sent so far")),
      (a.sent || []).length > 0 && h("div", { class: "sentpop-sent" }, [...a.sent].reverse().map((x) => h("div", { class: "sentpop-row" },
        h("span", { class: "sentpop-what" }, sentText(x)), h("span", { class: "muted" }, fmtWhen(x.at)),
        h("button", { class: "btn sm ghost icon", title: t("See what went out"), "aria-label": t("See what went out"),
          onclick: () => { closeFloat(); showSent(x.subset, x.n); } }, icon("history"))))),
      h("div", { class: "sentpop-acts" },
        pick.subset && h("button", { class: "btn sm ghost", onclick: () => { closeFloat(); previewSubset(pick.subset); } }, icon("file"), t("Open in Resume")),
        h("span", { class: "spacer" }),
        h("button", { class: "btn sm primary", id: "sentpop-send", disabled: !pick.subset, onclick: send }, icon("check"),
          (a.sent || []).length ? t("Mark as sent again") : t("Mark as sent"))),
    ].filter(Boolean));
  };
  paint();
  openFloat(td, panel, { minWidth: Math.max(td.offsetWidth, 340), onClose: dbvAfterClose,
    focus: panel.querySelector("#sentpop-subsets .lb-opt.on") || panel.querySelector(".lb-opt") });
  load(pick.subset);
}

const today = () => dbvYmd(new Date());

// a company's logo (downloaded into the data folder by Claude's fill), or its first letter
// the company's real logo, or nothing: never a made-up stand-in. `slot` keeps an empty space (table rows line up).
function companyLogo(c, cls = "", slot = false) {
  const box = h("span", { class: "co-logo " + cls, "aria-hidden": "true" });
  const none = () => { if (slot) { box.classList.add("none"); box.replaceChildren(); } else box.remove(); };
  if (!c.logo_url) { if (!slot) return null; none(); return box; }
  box.append(h("img", { src: c.logo_url, alt: "", loading: "lazy", onerror: none }));
  return box;
}

// ---- open postings (docs/JOB_HUNT.md, 2026-10-18) ----
const scanInfo = () => (H.data && H.data.scan) || { running: {}, keywords: [] };
// read now, or asked for a moment ago (H.starting, until the server has the run)
const scanning = (cid) => !!(scanInfo().running || {})[cid] || H.starting === "all" || (Array.isArray(H.starting) && H.starting.includes(cid));
// the sites a scan can't read yet, named: never "a company", which reads as all its sites (2026-11-03); one the
// AI was already asked to learn says so (`tried`, from the check after "Let AI learn"): "the AI has to learn it first"
// after it tried read as if nothing had been done (2026-11-04)
function unscannedSay(urls, tried = {}) {
  urls = urls || [];
  if (!urls.length) return t("Its careers site can't be scanned automatically yet: the AI has to learn it first");
  const before = urls.filter((u) => tried[u]), never = urls.filter((u) => !tried[u]);
  return [never.length && t("{sites} can't be scanned automatically yet: the AI has to learn it first", { sites: listOf(never.map(siteName)) }),
    before.length && t("{sites}: the AI tried to learn it, but the scan still can't read it", { sites: listOf(before.map(siteName)) })]
    .filter(Boolean).join(t("; "));
}
// every unreadable site of theirs was tried already: the button offers another try, not a first one
const allTried = (urls, tried = {}) => (urls || []).length > 0 && urls.every((u) => tried[u]);
const scanQueued = (cid) => (scanInfo().queued || []).includes(cid);   // in the run, after the companies before it
// the kinds of role the user goes for (jobhunt/postings.py clean_tracks); the server says which a posting is in
const huntTracks = () => scanInfo().tracks || [];
const anyTracks = () => huntTracks().some((tr) => (tr.keywords || []).length);
const trackName = (tr) => tr.name || listOf((tr.keywords || []).slice(0, 2)) || t("Untitled track");
const inTracks = (p) => !anyTracks() || (p.tracks || []).length > 0;

// the company's open postings, as one chip in the table (the ones matching the user's keywords)
// an empty Roles cell whose sites couldn't be read says so: "none yet" would read as "it has no openings"
function scanTrouble(c) {
  const ps = c.postings || {}, sc = ps.scan || {};
  const say = sc.at && sc.ok === false ? (sc.signed_out ? t("The site asks to sign in") : t("The last scan didn't work"))
    : ps.needs === "claude" ? unscannedSay(ps.unrouted, ps.tried)
    : ps.needs === "sites" ? t("No careers site to scan") : "";
  return say && h("span", { class: "fs-status warn" }, icon("alert"), say);
}

// beside the roles it has: what the count leaves out, short, the whole sentence on hover. "71 open" read as all of
// a company's roles while its campus site couldn't be read at all (2026-11-04)
function scanGap(c) {
  const ps = c.postings || {}, sc = ps.scan || {};
  const n = (ps.unrouted || []).length;
  const [say, why] = sc.at && sc.ok === false ? [t("The last scan didn't work"), t("The roles shown are from the scan before; the company's page says why")]
    : ps.needs === "claude" ? [n ? t("{n} site not read", { n }, "{n} sites not read") : t("A site not read"), unscannedSay(ps.unrouted, ps.tried)]
    : sc.ok && sc.error ? [t("Some pages didn't read"), sc.error]
    : sc.ok && sc.short ? [t("{n} of {all} read", { n: sc.short[0], all: sc.short[1] }), shortSay(sc.short)] : [];
  return say ? h("span", { class: "fs-status warn scan-gap", title: why }, icon("alert"), say) : null;
}

function openChip(c) {
  const ps = c.postings || {};
  const news = (ps.news || {}).new || 0;
  if (!ps.open) return null;
  return h("button", { class: "role-chip open-chip", title: t("{n} open on its sites", { n: ps.open }), onclick: () => openHunt("company", c.id) },
    icon("briefcase"), h("span", { class: "rc-name" }, t("{n} open", { n: ps.matching })), news > 0 && h("span", { class: "rc-new" }, t("{n} new", { n: news })));
}

// a scan started from the window or by Claude has ended (the browser it opened is closed by then): say what it found;
// the daily scan on opening says nothing, its news is in "Today"
function scanDone() {
  const run = scanInfo().last_run || {};
  const seen = H.lastRun;
  H.lastRun = run.at || 0;
  // a run the user stopped was said when they stopped it
  if (seen === undefined || !run.at || run.at === seen || run.auto || run.stopped) return;
  // counts only from sites that were read: a run that read none says why instead of "0 new"
  const parts = run.read === 0 ? [] : [t("{n} new", { n: run.new }), t("{n} closed", { n: run.closed })];
  if (run.failed) parts.push(t("{n} company couldn't be read", { n: run.failed }, "{n} companies couldn't be read"));
  const unrouted = run.unrouted || [];
  if (unrouted.length) parts.push(t("{n} site can't be scanned automatically yet: {sites}", { n: unrouted.length, sites: listOf(unrouted.map(siteName)) },
    "{n} sites can't be scanned automatically yet: {sites}"));
  if (run.no_site) parts.push(t("{n} company has no careers site", { n: run.no_site }, "{n} companies have no careers site"));
  if (run.reading) parts.push(t("reading the job descriptions of {n} matching roles to score them", { n: run.reading }));
  toast(t("Scan finished: {what}", { what: parts.join(" · ") }), { ms: 6000 });
}

// the job descriptions being read have all been read (or the user stopped it): say how many got a score
function readDone() {
  const last = scanInfo().read_last || {};
  const seen = H.readLast;
  H.readLast = last.at || 0;
  if (seen === undefined || !last.at || last.at === seen) return;
  const parts = [t("{n} roles scored", { n: last.read })];
  if (last.failed) parts.push(t("{n} pages didn't read", { n: last.failed }));
  toast((last.stopped ? t("Stopped reading job descriptions: {what}", { what: parts.join(" · ") })
    : t("Job descriptions read: {what}", { what: parts.join(" · ") })), { ms: 5000 });
}

async function scanCompanies(ids = null) {
  H.starting = ids || "all";   // the button spins from the click, not from the server's first word
  paintHunt();
  try {
    H.startReq = api("POST", "/api/hunt/scan", ids ? { companies: ids } : {});
    await H.startReq;
    H.starting = null;
    await loadHunt({ quiet: true });
  } catch (e) { toast(e.message); }
  finally { if (H.starting) { H.starting = null; paintHunt(); } }
}

// a scan the user stops: everything (ids null) or these companies. The company being read is let go and nothing it
// read is kept; the ones already scanned keep their results (Scanner.stop)
async function stopScan(ids = null) {
  try {
    // Stop pressed while the start is still on its way: the server would take the stop first (nothing to stop yet)
    // and then start the scan (CI, 2026-12-02). The stop follows the start.
    if (H.startReq) await H.startReq.catch(() => {});
    const r = await api("POST", "/api/hunt/scan/stop", ids ? { companies: ids } : {});
    if (!ids) toast(t("Scanning stopped. Companies already scanned keep their results; the one being read was left as it was."), { ms: 5000 });
    else if ((r.stopped || []).length || (r.dequeued || []).length) toast(t("Scan stopped. Its open roles are as the last finished scan left them."), { ms: 4000 });
    await loadHunt({ quiet: true });
  } catch (e) { toast(e.message); }
}

// a running scan's button: spinning with its progress, and a click stops it (hover says so). Same width either way
// The spinner and the stop square take one place, before the words, as a media player's play/pause does; under the
// pointer the label itself says "Stop scanning", so no tooltip repeats it
function stoppable(attrs, running, onStop) {
  return h("button", { ...attrs, class: (attrs.class || "btn sm") + " scan-stoppable", "aria-busy": "true",
    // the second press of the double click that started it stops nothing
    "aria-label": t("Click to stop scanning"), onclick: (e) => { if (e.detail < 2) onStop(e); } },
    h("span", { class: "ss-face" },
      h("span", { class: "ss-run" }, h("span", { class: "spin" }), running),
      h("span", { class: "ss-stop" }, icon("stop"), t("Stop scanning"))));
}

// while a run goes on: how far it got, counted the whole time (not only while a company is being read). Only Scan
// all's own run makes it spin (one company's Scan, or the AI's scan, is that company's)
function scanAllButton() {
  const sc = scanInfo(), b = sc.batch;
  const busy = !!(b && b.all) || H.starting === "all";
  if (busy) return stoppable({ id: "hunt-scan-all" },
    b && b.total > 1 ? t("Scanning {n} of {total}", { n: Math.min(b.done + 1, b.total), total: b.total }) : t("Scanning"), () => stopScan());
  const now = H.data.companies.filter((c) => (sc.running || {})[c.id]).map((c) => c.name);
  return h("button", { class: "btn sm", id: "hunt-scan-all",
    title: now.length ? t("Reading {names}", { names: listOf(now) }) : sc.last_all ? t("Last scanned {when}", { when: huntWhen(sc.last_all) }) : t("Reads every company's careers sites for open roles; a site with no scan route yet needs the AI to learn it first"),
    onclick: () => scanCompanies() }, icon("refresh"), t("Scan all"));
}

// a cell's first few of many, and a button that shows the rest there: 27 skills in one narrow column made a row as tall
// as the window (2026-12-29)
function cellSome(items, max) {
  if (items.length <= max + 1) return items;
  const more = h("button", { type: "button", class: "trk-tag cell-more", title: t("Show"), "aria-label": t("and {n} more", { n: items.length - max }),
    onclick: (e) => { e.stopPropagation(); more.replaceWith(...items.slice(max)); } }, "+" + (items.length - max));
  return [...items.slice(0, max), more];
}
// the first names of a long list in a notice, and the rest once asked for: 14 careers sites pushed the companies' table
// off the screen (2026-12-29). `open` is kept while the window is open.
const LONG_OPEN = new Set();
function longNames(key, names, sep, max = 3) {
  const open = LONG_OPEN.has(key), cut = names.length > max + 1;
  const joined = (xs) => (sep ? xs.join(sep) : listOf(xs));
  return { said: cut && !open ? joined([...names.slice(0, max), t("and {n} more", { n: names.length - max })]) : joined(names),
    toggle: cut && h("button", { type: "button", class: "linkish nb-all", "aria-expanded": String(open),
      onclick: () => { if (open) LONG_OPEN.delete(key); else LONG_OPEN.add(key); paintHunt(); } }, open ? t("Show less") : t("Show all")) };
}

// what the last day's scans brought, and the sites Claude still has to learn once
function scanNews() {
  const d = H.data;
  const names = Object.fromEntries(d.companies.map((c) => [c.id, c]));
  const learn = d.companies.filter((c) => (c.postings || {}).needs === "claude");
  const noSites = d.companies.filter((c) => (c.postings || {}).needs === "sites");
  const slow = d.companies.filter((c) => ((c.postings || {}).browser || []).length > 0);
  // "nothing new" beside a scan that didn't work would read as "read fine, found nothing"
  const broke = d.companies.filter((c) => { const sc = (c.postings || {}).scan || {}; return sc.at && sc.ok === false && !scanning(c.id); });
  const readToday = d.companies.some((c) => { const sc = (c.postings || {}).scan || {}; return sc.ok && Date.now() - Date.parse(sc.at) < 864e5; });
  const rows = (d.changes || []).map((ch) => {
    const c = names[ch.company];
    if (!c) return null;
    const parts = [ch.new.length && t("{n} new", { n: ch.new.length }), ch.closed.length && t("{n} closed", { n: ch.closed.length }),
      ch.changed.length && t("{n} changed", { n: ch.changed.length })].filter(Boolean);
    // a role opens its company's page at that role; "and N more" at the list of them
    return h("div", { class: "news-row" },
      h("button", { class: "linkish news-co", onclick: () => openHunt("company", c.id) }, companyLogo(c), c.name),
      h("span", { class: "muted" }, parts.join(" · ")),
      h("span", { class: "news-items" }, ch.new.slice(0, 4).map((p) => h("button", { type: "button", class: "news-item", "data-id": p.id, onclick: () => openCompanyAt(c.id, p.id) }, p.title)),
        ch.new.length > 4 && h("button", { type: "button", class: "linkish news-more", onclick: () => openCompanyAt(c.id) }, t("and {n} more", { n: ch.new.length - 4 }))));
  }).filter(Boolean);
  const folded = store("fold:hunt-today") === "1";
  // folds from its title like a card, and stays folded; the roles you look for stay in the head either way
  const box = h("div", { class: "scan-news" + (folded ? " folded" : ""), id: "hunt-today" },
    // "nothing new" only after a scan that read a site; with none read, the bars below say why
    h("div", { class: "sn-head" },
      h("button", { type: "button", class: "sn-fold", "aria-expanded": String(!folded), title: folded ? t("Show") : t("Hide"),
        onclick: (e) => {
          const now = box.classList.toggle("folded");
          e.currentTarget.setAttribute("aria-expanded", String(!now));
          e.currentTarget.title = now ? t("Show") : t("Hide");
          store("fold:hunt-today", now ? "1" : null);
        } }, icon("down"), h("b", null, t("Today")), rows.length > 0 && h("span", { class: "card-n" }, num(rows.length))),
      h("span", { class: "muted sn-none" }, rows.length || !readToday ? "" : t("nothing new from the last day's scans")),
      h("span", { class: "spacer" }), tracksButton()),
    rows,
    learn.length > 0 && (() => {
      // each site on the side it is on: one company can have a site the AI tried and one it never saw
      const named = (tried) => learn.map((c) => {
        const all = c.postings.unrouted || [];
        if (!all.length) return tried ? "" : c.name;
        const us = all.filter((u) => !!(c.postings.tried || {})[u] === tried);
        return us.length ? t("{company} ({sites})", { company: c.name, sites: listOf(us.map(siteName)) }) : "";
      }).filter(Boolean);
      const f = longNames("learn", named(false), t("; ")), g = longNames("again", named(true), t("; "));
      const first = f.said, again = g.said;
      return h("div", { class: "note-bar" }, icon("sparkle"), h("span", { class: "nb-text" }, [
        first && t("Can't be scanned automatically yet: {sites}. The AI reads each once and records how; after that, scans need no AI.", { sites: first }),
        again && t("The AI tried these and the scan still can't read them: {sites}.", { sites: again })].filter(Boolean).join(" "), " ", f.toggle || g.toggle),
        h("button", { class: "btn sm", "data-ai": aiKey("learn", learn), title: ui.chat.available ? null : missingAgentText(), disabled: !ui.chat.available, onclick: () => askLearn(learn) },
          icon("sparkle"), first ? t("Let AI learn them") : t("Let AI try again")));
    })(),
    slow.length > 0 && (({ said, toggle }) => h("div", { class: "note-bar", id: "hunt-browser-routes" }, icon("bolt"), h("span", { class: "nb-text" },
      t("The scan still opens a browser to read the careers sites of {names}: their recorded routes read the drawn page. Rewritten to call each site's own API, they are read by code alone, with no browser.",
        { names: said }), " ", toggle),
      h("button", { class: "btn sm", "data-ai": aiKey("api", slow), title: ui.chat.available ? null : missingAgentText(), disabled: !ui.chat.available, onclick: () => askApi(slow) },
        icon("sparkle"), t("Let AI switch them to API reads"))))(longNames("slow", slow.map((c) => c.name), null)),
    noSites.length > 0 && (({ said, toggle }) => h("div", { class: "note-bar" }, icon("alert"), h("span", { class: "nb-text" },
      t("{names}: no careers site known yet.", { names: said }), " ", toggle),
      h("button", { class: "btn sm", "data-ai": aiKey("fill", noSites), title: ui.chat.available ? null : missingAgentText(), disabled: !ui.chat.available, onclick: () => askFill(noSites) }, icon("sparkle"), t("Ask AI to find them"))))(longNames("nosites", noSites.map((c) => c.name), null, 6)),
    broke.length > 0 && (({ said, toggle }) => h("div", { class: "note-bar warn" }, icon("alert"), h("span", { class: "nb-text" },
      t("{names}: the last scan didn't work; their pages say why.", { names: said }), " ", toggle)))(longNames("broke", broke.map((c) => c.name), null, 6)));
  return box;
}

// a company's page, scrolled to one of its roles (or to its open roles): the role is made visible first,
// whatever hides it there (the folded card, the search, the keyword filter, the "show more" limit, a folded group)
async function openCompanyAt(cid, pid = null) {
  await openHunt("company", cid);
  const v = H.view;
  if (!v || !v.company || v.company.id !== cid) return;
  const p = pid && (v.postings || []).find((x) => x.id === pid);
  if (pid && !p) { toast(t("This role is no longer listed")); }
  store("fold:company-postings", null);
  if (p && !p.closed && !p.stale) {
    const q = (H.pq || "").trim().toLowerCase();
    if (q && ![p.title, p.location, p.category].join(" ").toLowerCase().includes(q)) H.pq = "";
    if (!inTracks(p)) H.pall = true;
    const shown = (v.postings || []).filter((x) => !x.closed && !x.stale && (H.pall || inTracks(x)));
    const i = shown.findIndex((x) => x.id === pid);
    if (i >= (H.plimit || 120)) H.plimit = i + 1 + 40;
  }
  paintHunt();
  const sc = $("#fillspace .hunt-scroll");
  const el = (p && sc && sc.querySelector(`.post-row[data-id="${CSS.escape(p.id)}"]`)) || (sc && sc.querySelector(".postings-card"));
  if (!el) return;
  const fold = el.closest("details");
  if (fold) fold.open = true;
  el.scrollIntoView({ block: p ? "center" : "start" });
  el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
}

// a button's key for asking the AI about these companies: one company's buttons share it, wherever they are
const aiKey = (what, cs) => what + ":" + cs.map((c) => c.id).join(",");
// a site as the user knows it: its address without the scheme, www or a trailing slash
const siteName = (url) => String(url || "").replace(/^https?:\/\/(www\.)?/i, "").replace(/\/?#?\/?$/, "");   // and a bare "/#/"

// what a hunt button asked the AI for, looked for in fresh data once its chat ends (aiRun's check)
// `ids`: the companies whose scan the work waits on. A chat that ended while one of them was still being scanned is
// judged once that scan ends: judged before, it had no "can't read this site" yet and passed (货拉拉, 2026-11-10)
const SCAN_SETTLE_MS = 60 * 60 * 1000;
const huntCheck = (fn, ids = []) => async () => {
  await loadHunt({ quiet: true });
  const scanning = () => H.data && ids.some((id) => ((H.data.scan || {}).running || {})[id]);
  for (const end = Date.now() + SCAN_SETTLE_MS; scanning() && Date.now() < end;) {
    await new Promise((ok) => setTimeout(ok, 2000));
    await loadHunt({ quiet: true });
  }
  return H.data ? fn(H.data) : null;
};
const huntOf = (d, ids) => d.companies.filter((c) => ids.includes(c.id));

function askLearn(cs) {
  const ids = cs.map((c) => c.id);
  // learnt means the scan reads every site by itself now: none left that it can't read
  const check = huntCheck((d) => {
    const left = huntOf(d, ids).filter((c) => (c.postings || {}).needs === "claude");
    if (!left.length) return { ok: true, say: t("Every careers site of {names} is scanned automatically now", { names: listOf(huntOf(d, ids).map((c) => c.name)) }) };
    const sites = listOf(left.map((c) => ((c.postings.unrouted || []).length ? listOf(c.postings.unrouted.map(siteName)) : c.name)));
    // kept, so every place says "the AI tried" from now on; whose fault it is the check can't know (one time the AI
    // found the list, the scan didn't know that kind of address), so it says only what is so
    for (const c of left) api("POST", `/api/hunt/companies/${encodeURIComponent(c.id)}/learn-tried`, { sites: c.postings.unrouted || [] }).catch(() => {});
    return { ok: false, say: t("The AI tried, but the scan still can't read: {sites}. Its chat says what it found.", { sites }),
      again: t("{sites} still can't be scanned automatically. Record how to read each with scan-route, or tell me which step failed and the error you got.", { sites }) };
  }, ids);
  // the sites no scan reads, named: a site the scan reads already is never handed to the AI (星河科技, 2026-11-03:
  // asked for "its careers sites", the AI recorded its Feishu list too, and every role there came in twice)
  const named = cs.map((c) => [c, c.unrouted || (c.postings || {}).unrouted || []]);
  const ask = named.every(([, u]) => u.length)
    ? t("Learn to read these careers sites, and only these: {sites}. The companies' other sites are scanned automatically already: leave them alone. For each one, first see whether its list is on a recruiting system the scan reads through its API (then give the site that list); only a list no API reads gets a scan route.",
      { sites: named.map(([c, u]) => t("{company} ({sites})", { company: c.name, sites: listOf(u) })).join("; ") })
    : t("Learn to read the careers sites of {names} that the scan can't read yet (show says which), and only those. For each one, first see whether its list is on a recruiting system the scan reads through its API (then give the site that list); only a list no API reads gets a scan route.",
      { names: listOf(cs.map((c) => c.name)) });
  aiRun(aiKey("learn", cs), () => sendChat(ask, { fresh: true, title: t("Learn the careers sites of {names}", { names: listOf(cs.map((c) => c.name)) }) }), check);
}

// a read the site's own count says is short: what was read, of how many, and that nothing unread was closed
const shortSay = (sh) => t("read {n} of the {all} roles its site lists; the rest weren't read, and none of them was closed", { n: sh[0], all: sh[1] });

function askShort(c, sh) {
  const check = huntCheck((d) => {
    const x = huntOf(d, [c.id])[0];
    const s2 = x && ((x.postings || {}).scan || {});
    if (!x || !s2.short) return { ok: true, say: t("Every role {name}'s site lists is read now", { name: c.name }) };
    return { ok: false, say: t("{name}: the scan still reads {n} of {all}. Its chat says what the AI found.", { name: c.name, n: s2.short[0], all: s2.short[1] }),
      again: t("{name}'s scan still reads {n} of the {all} roles its site lists. Find where the rest go missing, fix the route and send it with scan-route, or tell me which step failed and the error.", { name: c.name, n: s2.short[0], all: s2.short[1] }) };
  }, [c.id]);
  aiRun(aiKey("short", [c]), () => sendChat(t("{name}'s scan read {n} of the {all} roles its careers site says it lists. Find where the rest go missing (pages it stops before, a filter, roles kept as one, a page that timed out), fix its scan route and send it again with scan-route, until the counts agree.",
    { name: c.name, n: sh[0], all: sh[1] }), { fresh: true, title: t("Fix the scan of {company}", { company: c.name }) }), check);
}

// routes that read the drawn page: the AI rewrites each to call the site's own API, so scans need no browser
// (2026-11-16: even a site a company built itself is read by code wherever that can be done)
function askApi(cs) {
  const ids = cs.map((c) => c.id);
  const pages = (c) => (c.postings.browser || []).map((p) => p.why ? t("{page} ({why})", { page: p.url, why: p.why }) : p.url).join("; ");
  const check = huntCheck((d) => {
    const left = huntOf(d, ids).filter((c) => ((c.postings || {}).browser || []).length);
    if (!left.length) return { ok: true, say: t("The careers sites of {names} are read with no browser now", { names: listOf(huntOf(d, ids).map((c) => c.name)) }) };
    const names = listOf(left.map((c) => c.name));
    return { ok: false, say: t("Still read in the browser: {names}. Its chat says why.", { names }),
      again: t("These pages are still read in the browser: {pages}. Call the API each page gets its list from, or tell me why none can be called.",
        { pages: left.map((c) => `${c.name}: ${pages(c)}`).join("\n") }) };
  }, ids);
  const ask = t("The scan reads these companies' recorded routes in a browser, because their scripts read the drawn page:\n{pages}\nFor each page, find the API the page gets its list from (its network requests) and rewrite the script to call it with fetch, returning {postings, total} from the JSON, with no document, DOMParser, XMLHttpRequest or h.waitFor. Send each route again with scan-route; it says which pages still need the browser. Keep a page reading the drawn page only when no API gives the list (it is in the HTML alone, or every call is signed by the page's code), and say so.",
    { pages: cs.map((c) => `- ${c.name}: ${pages(c)}`).join("\n") });
  aiRun(aiKey("api", cs), () => sendChat(ask, { fresh: true, title: t("Read {names} with no browser", { names: listOf(cs.map((c) => c.name)) }) }), check);
}

// a role's track: the one it was put in, else the first its title is in ("" none)
const trackOf = (a) => (a.tracks || [])[0] || "";
const trackLabel = (id) => { const tr = huntTracks().find((x) => x.id === id); return tr ? trackName(tr) : ""; };

// why its description reads like another track: the words of each, in how many of its duties' lines
function trackHintText(a) {
  const hint = a.track_hint;
  if (!hint) return "";
  const list = (ws) => new Intl.ListFormat(document.documentElement.lang || undefined, { type: "conjunction" })
    .format(ws.map(([w, n]) => t("{word} in {n} line", { word: w, n }, "{word} in {n} lines")));
  const own = hint.from ? (hint.own.length ? t("{track}'s words: {words}.", { track: trackLabel(hint.from), words: list(hint.own) })
    : t("{track}'s words aren't in them.", { track: trackLabel(hint.from) })) : "";
  return [t("Its duties read more like {track}: {words}.", { track: trackLabel(hint.track), words: list(hint.words) }), own].filter(Boolean).join(" ");
}

// a posting's tracks, as small tags beside its title
function trackTags(p) {
  const by = Object.fromEntries(huntTracks().map((tr) => [tr.id, tr]));
  const ts = (p.tracks || []).filter((x) => by[x]);
  return ts.length ? h("span", { class: "trk-tags" }, ts.map((x) => h("span", { class: "trk-tag", "data-track": x }, trackName(by[x])))) : null;
}

// a role's search text: every word its row shows (title, company, place, kind, batch, tracks, "new", dates),
// so whatever the user reads on a row finds it (2026-11-30: "校招" found nothing)
function postingMatches(p, q, extra = []) {
  if (!q) return true;
  const by = Object.fromEntries(huntTracks().map((tr) => [tr.id, tr]));
  return [p.title, p.company_name, p.location, p.category, p.batch && t(BATCH_NAMES[p.batch] || p.batch), p.batch,
    ...(p.tracks || []).filter((x) => by[x]).map((x) => trackName(by[x])),
    p.posted && t("posted {date}", { date: p.posted }), p.deadline && t("closes {date}", { date: p.deadline }), ...extra]
    .filter(Boolean).join(" ").toLowerCase().includes(q);
}

// the tracks, in the head of Today: what is set up, one click to change it
function tracksButton() {
  const trs = huntTracks().filter((tr) => (tr.keywords || []).length);
  return h("button", { class: "btn sm ghost trk-btn", id: "hunt-tracks", title: t("The kinds of role you go for, each with the words its titles use"),
    onclick: () => editTracks() }, icon("filter"),
  // in a span: a bare text node in the centred button can't be cut with an ellipsis, so a long name stuck out on both sides
  h("span", null, trs.length ? t("Tracks: {names}", { names: listOf(trs.map(trackName)) }) : t("Set up your tracks")));
}

// a track's kinds of company, as toggles grouped by country: the user's countries and the kinds every country has;
// other countries behind "Other countries" (always shown when one of theirs is picked)
function trackNatures(r, labelId) {
  const box = h("div", { class: "trk-nats", role: "group", "aria-labelledby": labelId });
  let more = false;
  const paint = () => {
    const opts = natureOptions();
    const picked = new Set(opts.filter((o) => r.natures.includes(o.value)).map((o) => o.group));
    const show = opts.filter((o) => !o.more || more || picked.has(o.group));
    const groups = [];
    for (const o of show) { const g = groups.find((x) => x.name === o.group); if (g) g.opts.push(o); else groups.push({ name: o.group, opts: [o] }); }
    const hidden = show.length < opts.length;
    box.replaceChildren(...groups.map((g) => h("div", { class: "trk-nat-group" }, h("span", { class: "trk-nat-country" }, g.name),
      h("div", { class: "trk-nat-pills" }, g.opts.map((o) => {
        const on = r.natures.includes(o.value);
        return h("button", { type: "button", class: "trk-nat" + (on ? " on" : ""), "aria-pressed": String(on), "data-nature": o.value,
          onclick: () => { r.natures = on ? r.natures.filter((x) => x !== o.value) : [...r.natures, o.value]; paint(); } }, o.label);
      })))),
    h("div", { class: "trk-nat-foot" },
      h("span", { class: "trk-nat-any" }, r.natures.length ? t("{n} picked", { n: r.natures.length }) : t("any company")),
      (hidden || more) && h("button", { type: "button", class: "linkish trk-nat-more", "aria-expanded": String(more),
        onclick: () => { more = !more; paint(); } }, more ? t("Fewer countries") : t("Other countries"))));
  };
  paint();
  return box;
}

// Tracks, edited in a dialog: nothing is saved until Done (a pick inside a dialog waits for Done)
function editTracks() {
  const root = $("#modal-root");
  if (root.firstChild) return;
  let rows = huntTracks().map((tr) => ({ ...tr, keywords: (tr.keywords || []).join(", "), exclude: (tr.exclude || []).join(", "), natures: [...(tr.natures || [])] }));
  if (!rows.length) rows = [{ id: "", name: "", keywords: "", exclude: "", subset: "", natures: [] }];
  const choices = subsets().filter((x) => x.id !== ALL);
  const list = h("div", { class: "trk-list" });
  const close = () => { root.replaceChildren(); document.removeEventListener("keydown", onKey, true); };
  const onKey = (e) => { if (e.key === "Escape" && !Float.cur) { e.stopPropagation(); close(); } };
  const field = (label, input) => h("label", { class: "trk-field" }, h("span", { class: "trk-lab" }, label), input);
  const paint = () => {
    list.replaceChildren(...rows.map((r, i) => h("div", { class: "trk-row", "data-i": String(i) },
      h("div", { class: "trk-top" },
        h("input", { class: "trk-name", value: r.name, placeholder: t("Track name, e.g. AI 应用工程师"), "aria-label": t("Track name"), spellcheck: "false",
          oninput: (e) => { r.name = e.target.value; } }),
        uiSelect({ label: t("Resume for this track"), value: choices.some((x) => x.id === r.subset) ? r.subset : null,
          placeholder: t("Resume: any"), cls: "trk-subset",
          options: [{ value: null, label: t("Resume: any") }, ...choices.map((x) => ({ value: x.id, label: subsetName(x) }))],
          onChange: (v) => { r.subset = v || ""; } }).el,
        h("button", { class: "btn sm ghost trk-del", title: t("Remove this track"), "aria-label": t("Remove this track"),
          onclick: () => { rows.splice(i, 1); paint(); } }, icon("trash"))),
      field(t("Titles with any of"), h("input", { class: "trk-kw", value: r.keywords, spellcheck: "false", placeholder: t("AI, Agent, 大模型, LLM, AI+应用"),
        oninput: (e) => { r.keywords = e.target.value; } })),
      field(t("But not"), h("input", { class: "trk-ex", value: r.exclude, spellcheck: "false", placeholder: t("销售, 售前"),
        oninput: (e) => { r.exclude = e.target.value; } })),
      // none picked: every company; some: only companies of those kinds (a company not filled in yet: none)
      h("div", { class: "trk-field trk-nat-field" }, h("span", { class: "trk-lab", id: `trk-nat-lab-${i}` }, t("Only at")),
        trackNatures(r, `trk-nat-lab-${i}`)))));
  };
  paint();
  const done = async () => {
    try {
      await api("PUT", "/api/hunt/scan-settings", { tracks: rows.map((r) => ({ id: r.id, name: r.name.trim(), keywords: r.keywords, exclude: r.exclude, subset: r.subset, natures: r.natures })) });
      close();
      await loadHunt({ quiet: true });
      toast(t("Tracks saved"));
    } catch (e) { toast(e.message); }
  };
  root.replaceChildren(h("div", { class: "modal-back", onmousedown: besideDialog(() => close()) },
    h("div", { class: "modal trk-modal", role: "dialog", "aria-modal": "true", "aria-label": t("Your tracks") },
      h("h3", null, t("Your tracks")),
      h("p", null, t("One track per kind of role you go for. A role is picked for you when its title has one of a track's words; separate words with commas, and join two with + when a title needs both. Two or three letters (AI, ML) count only as a whole word.")),
      list,
      h("div", { class: "trk-more" },
        h("button", { class: "btn sm", onclick: () => { rows.push({ id: "", name: "", keywords: "", exclude: "", subset: "", natures: [] }); paint(); const n = list.querySelectorAll(".trk-name"); n[n.length - 1].focus(); } },
          icon("plus"), t("Add a track")),
        h("button", { class: "btn sm", disabled: !ui.chat.available, title: ui.chat.available ? t("The AI sets them up from your resume subsets and the words real postings use") : missingAgentText(),
          onclick: () => { close(); askTracks(); } }, icon("sparkle"), t("Let AI set them up"))),
      h("div", { class: "acts" }, h("button", { class: "btn", onclick: close }, t("Cancel")), h("button", { class: "btn primary", onclick: done }, t("Done"))))));
  document.addEventListener("keydown", onKey, true);
  const first = list.querySelector(".trk-name");
  if (first) first.focus();
}

function askTracks() {
  const before = JSON.stringify(huntTracks());
  const check = huntCheck(() => anyTracks() && JSON.stringify(huntTracks()) !== before
    ? { ok: true, say: t("Tracks set up: {names}", { names: listOf(huntTracks().map(trackName)) }) }
    : { ok: false, say: t("No tracks were saved. Its chat says why."), again: t("Save the tracks with `tracks --stdin` now.") });
  aiRun("tracks", () => sendChat(t("Set up my tracks: one per kind of role I go for, from my resume subsets and what you know about what I want, each with the words real postings use in their titles and the resume subset it goes out with. Then check them against one company's titles and tell me what you set up."),
    { fresh: true, title: t("Set up tracks") }), check);
}

// ---- Matching roles: every company's open roles that fall in a track, in one list
// fetched again once per change of the tracker: what a "hunt" event reloads into H.data, signed here
const pickedSig = (d) => (d.scan.last_run || {}).at + "|" + JSON.stringify(huntTracks()) + "|" + d.companies.reduce((k, c) => k + ((c.postings || {}).matching || 0), 0)
  + "|" + JSON.stringify(d.scan.reading || null) + "|" + d.applications.filter((x) => x.jd).length   // a role added from here gets its fit once its description is read
  + "|" + (H.resumeDigest || "")   // a change of the resume or a skill level scores the roles again (the server works it out)
  + "|" + (d.day || "");   // a new day: a role past its closing date, or a year old, is no longer open (2026-12-17)

// the resume file changed (the window's own save, Claude's, or an editor's): the matching roles' scores follow it
function huntAfterResumeChange(digest) {
  H.resumeDigest = digest || String(Date.now());
  pickedAhead();
}
async function loadPicked() {
  if (H.pickedLoading) { H.pickedAgain = true; return; }   // a change meanwhile: fetched again after this one
  H.pickedLoading = true;
  try {
    do {
      H.pickedAgain = false;
      try { H.picked = await api("GET", "/api/hunt/matches"); } catch (e) { toast(e.message); }
    } while (H.pickedAgain);
  } finally { H.pickedLoading = false; }
  if (W.ws === "fill" && H.tab === "picked" && !H.page) paintHunt();
}
// fetched with the rest of Applying, not when its tab is first opened: the tab then opens at once (2026-11-13:
// this tab alone showed "Loading…" for a long time)
function pickedAhead() {
  if (!H.data || !anyTracks()) return;
  const sig = pickedSig(H.data);
  if (H.pickedSig !== sig) { H.pickedSig = sig; loadPicked(); }
}

function pickedPage() {
  const d = H.data;
  const head = h("div", { class: "hunt-head" }, h("h1", null, t("Matching roles")),
    h("p", null, t("Open roles from every company you follow whose titles fall in one of your tracks, newest first. Nothing here uses the AI: it is your tracks' words against each title.")));
  if (!anyTracks()) {
    // first use: what a track is, shown as two made-up ones, then the two ways to get one. Left-aligned with the
    // heading, no box: one column the eye reads top to bottom
    const sample = (name, words, not) => h("li", { class: "trk-ex" },
      h("span", { class: "trk-ex-name" }, name),
      h("span", { class: "trk-tags" }, words.split(/[,，]\s*/).map((w) => h("span", { class: "trk-tag" }, w))),
      not && h("span", { class: "trk-ex-not" }, t("except {words}", { words: not })));
    return [h("div", { class: "hunt-head" }, h("h1", null, t("Matching roles"))),
      h("section", { class: "trk-empty", "aria-labelledby": "trk-empty-title" },
        h("h2", { id: "trk-empty-title" }, t("Tell it which kinds of role you go for")),
        h("p", null, t("Each kind is a track: a name and the words its titles use. Every scan then picks the matching roles out of all your companies, no AI needed.")),
        h("ul", { class: "trk-ex-list", "aria-label": t("For example") },
          sample(t("Backend engineer"), t("Backend, Java, Go, Server"), t("Test")),
          sample(t("Product manager"), t("Product manager, PM, Product+Strategy"), "")),
        h("div", { class: "trk-empty-do" },
          h("button", { class: "btn primary", disabled: !ui.chat.available, title: ui.chat.available ? null : missingAgentText(), "data-ai": "tracks", onclick: askTracks }, icon("sparkle"), t("Let AI set them up")),
          h("button", { class: "btn", onclick: () => editTracks() }, icon("plus"), t("Set them up myself"))),
        h("p", { class: "trk-empty-hint" }, t("The AI builds them from your resume subsets and the titles your companies really use; you can change them after.")))];
  }
  pickedAhead();
  const m = H.picked;
  if (!m) return [head, h("div", { class: "muted" }, t("Loading…"))];
  const trs = huntTracks().filter((tr) => (tr.keywords || []).length);
  const cur = trs.some((tr) => tr.id === H.ptrack) ? H.ptrack : "";
  const q = (H.pq2 || "").trim().toLowerCase();
  const fresh = H.pnew ? new Date(Date.now() - 7 * 864e5).toISOString().slice(0, 10) : "";
  const byCo = Object.fromEntries(d.companies.map((c) => [c.id, c]));
  const shown = m.postings.filter((p) => (!cur || p.tracks.includes(cur)) && (!p.app || H.papplied)
    && (!fresh || (p.first_seen || "").slice(0, 10) >= fresh)
    && postingMatches(p, q, [byCo[p.company] && byCo[p.company].short_of && shortOfText(byCo[p.company])]));
  // best fit first: a role whose description was compared with its track's resume, by its score; the rest after,
  // newest first as before
  const byFit = H.psort === "fit" && m.ranked;
  // what the user really has comes first once any skill has a level; the resume's coverage breaks ties
  const fitKey = (p) => (p.fit ? (p.fit.real ?? p.fit.score) * 1000 + p.fit.score : -1);
  if (byFit) shown.sort((a, b) => fitKey(b) - fitKey(a));
  const seg = (id, label, n) => h("button", { type: "button", class: "trk-seg" + (cur === id ? " on" : ""), "aria-pressed": String(cur === id),
    onclick: () => { H.ptrack = id; H.plimit2 = 0; paintHunt(); } }, h("span", { class: "trk-seg-t" }, label), h("span", { class: "n" }, num(n)));
  const limit = H.plimit2 || 150;
  const row = (p) => h("div", { class: "post-row picked-row", "data-id": p.id },
    byCo[p.company] ? companyLogo(byCo[p.company]) : null,
    h("div", { class: "pr-main" },
      h("a", { class: "pr-title", href: p.url || null, "data-ext": p.url ? "" : null }, p.title),
      trs.length > 1 && trackTags(p),
      fitBadge(p),
      h("span", { class: "pr-meta" }, [h("button", { class: "linkish pk-co", onclick: () => openCompanyAt(p.company, p.id) }, p.company_name),
        p.location, p.batch && t(BATCH_NAMES[p.batch] || p.batch), p.posted && t("posted {date}", { date: p.posted }),
        p.deadline && h("span", { class: "c-due" + (p.deadline < today() ? " late" : "") }, t("closes {date}", { date: p.deadline })),
        // an employer that takes only citizens or residents the user's profile says they aren't
        byCo[p.company] && byCo[p.company].short_of && h("span", { class: "c-due late pk-short" }, shortOfText(byCo[p.company]))]
        .filter(Boolean).flatMap((x, i) => (i ? [" · ", x] : [x])))),
    p.app ? h("button", { class: "btn sm ghost pr-added", title: t("In your applications: open it"), onclick: () => openHunt("app", p.app) }, icon("check"), t("Added"))
      : h("button", { class: "btn sm", title: t("Add it to your applications"), onclick: async () => { await applyPosting(p); H.pickedSig = null; } }, icon("plus"), t("Want to apply")));
  const short = d.companies.filter((c) => ((c.postings || {}).scan || {}).short);
  return [head,
    h("div", { class: "picked-tracks" }, trackBar([trs.length > 1 && seg("", t("All tracks"), m.total), ...trs.map((tr) => seg(tr.id, trackName(tr), m.counts[tr.id] || 0))])),
    h("div", { class: "hunt-tools picked-tools" },
      h("button", { class: "btn ghost", id: "picked-edit-tracks", onclick: () => editTracks() }, icon("pen"), t("Edit tracks")),
      h("span", { class: "spacer" }),
      m.ranked && uiSelect({ id: "picked-sort", value: byFit ? "fit" : "new", cls: "pk-sort", label: t("Order"),
        options: [{ value: "new", label: t("Newest first") }, { value: "fit", label: t("Best fit first") }],
        onChange: (v) => { H.psort = v; H.plimit2 = 0; paintHunt(); } }).el,
      h("button", { class: "btn ghost" + (H.pnew ? " on" : ""), "aria-pressed": String(!!H.pnew), onclick: () => { H.pnew = !H.pnew; paintHunt(); } }, t("New this week")),
      h("button", { class: "btn ghost" + (H.papplied ? " on" : ""), "aria-pressed": String(!!H.papplied), onclick: () => { H.papplied = !H.papplied; paintHunt(); } }, t("Show added")),
      searchBox("picked-search", H.pq2 || "", t("Search these roles"), (v) => { H.pq2 = v; })),
    rankBar(m, trs),
    short.length > 0 && h("div", { class: "note-bar warn" }, icon("alert"), h("span", { class: "nb-text" },
      t("Read in part, so roles may be missing here: {names}", { names: listOf(short.map((c) => t("{company} ({n} of {all})", { company: c.name, n: c.postings.scan.short[0], all: c.postings.scan.short[1] }))) }))),
    shown.length ? h("div", { class: "post-list picked-list" }, shown.slice(0, limit).map(row),
      shown.length > limit && h("button", { class: "btn sm ghost", onclick: () => { H.plimit2 = limit + 200; paintHunt(); } }, t("Show {n} more", { n: Math.min(200, shown.length - limit) })))
      : h("div", { class: "hunt-empty" }, m.total ? t("Nothing matches") : t("No open role at the companies you follow is in your tracks yet. Scan them, or widen a track's words."))];
}

// The tracks: one row unless opened (2026-12-17: about 40 tracks took six rows above the list). Folded, the row
// keeps the tracks that fit and the one picked, wherever it is in the list; "More tracks" opens the rest. Open or
// folded is remembered. With every track on one row anyway there is nothing to open, and no button.
let TRK_RO = null;
function trackBar(segs) {
  const open = store("picked-tracks-open") === "1";
  const more = h("button", { type: "button", class: "trk-seg trk-unfold", "aria-expanded": String(open),
    onclick: () => { store("picked-tracks-open", open ? null : "1"); paintHunt(); } });
  const bar = h("div", { class: "trk-segs" + (open ? "" : " folded"), role: "group", "aria-label": t("Your tracks") }, segs.filter(Boolean), more);
  if (TRK_RO) TRK_RO.disconnect();
  TRK_RO = new ResizeObserver(() => fitTracks(bar, more, open));
  TRK_RO.observe(bar);
  return bar;
}
function fitTracks(bar, more, open) {
  if (!bar.isConnected) return;
  const segs = [...bar.querySelectorAll(".trk-seg:not(.trk-unfold)")];
  segs.forEach((x) => { x.hidden = false; });
  more.hidden = true;
  bar.classList.add("folded");   // one row, at full width: how much room the row has, and each track's own width
  const cs = getComputedStyle(bar);
  const room = bar.getBoundingClientRect().width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)
    - parseFloat(cs.borderLeftWidth) - parseFloat(cs.borderRightWidth);
  const gap = parseFloat(cs.columnGap) || 0;
  const w = segs.map((x) => x.getBoundingClientRect().width);
  const width = (ws) => ws.reduce((a, b) => a + b, 0) + gap * Math.max(0, ws.length - 1);
  if (width(w) <= room + 0.5) {   // every track on one row: nothing to fold, and the bar as wide as its tracks
    bar.classList.remove("folded");
    return;
  }
  more.hidden = false;
  if (open) {
    bar.classList.remove("folded");
    more.replaceChildren(t("Fewer"), icon("up"));
    return;
  }
  more.replaceChildren(t("More tracks"), h("span", { class: "n" }, String(segs.length)), icon("down"));
  // the tracks that fit before the button, in order; the picked one, further on, takes the place of the last ones
  const left = room - more.getBoundingClientRect().width - gap;
  const keep = [];
  for (let i = 0; i < segs.length && width([...keep.map((k) => w[k]), w[i]]) <= left; i++) keep.push(i);
  const on = segs.findIndex((x) => x.classList.contains("on"));
  if (on >= 0 && !keep.includes(on)) {
    while (keep.length && width([...keep.map((k) => w[k]), w[on]]) > left) keep.pop();
    keep.push(on);
  }
  segs.forEach((x, i) => { x.hidden = !keep.includes(i); });
  more.querySelector(".n").textContent = String(segs.length - keep.length);
}

// how well a picked role's description fits its track's resume: a word match, and it says so on hover
function fitBadge(p) {
  const f = p.fit;
  if (!f) return null;
  const tip = [t("Skills its description names that your resume “{name}” names too: {words}", { name: subsetName(subsets().find((x) => x.id === f.subset)) || f.subset, words: listOf(f.hit) || "—" }),
    t("Not in your resume: {words}", { words: listOf(f.miss) || "—" }), ...masteryTip(f)].join("\n");
  const n = f.real ?? f.score;
  return h("span", { class: "pk-fit" + (n >= 60 ? " hi" : n < 30 ? " lo" : ""), title: tip }, fitLabel(f));
}

// "Mastery 40% · coverage 60% (2 not rated)": the second number only once one of its skills has a level
function fitLabel(f) {
  if (f.real == null) return t("Coverage {n}%", { n: f.score });
  const left = (f.unrated || []).length;
  return left ? t("Mastery {n}% · coverage {m}% ({k} not rated)", { n: f.real, m: f.score, k: left })
    : t("Mastery {n}% · coverage {m}%", { n: f.real, m: f.score });
}

// the rules' second number: how much of the description's ask the user really has (the skill levels, resume/skills.py)
function masteryTip(f) {
  if (f.real == null) return [t("Rate your skills under Skills in the resume, and this also shows how much of it you really have."),
    (f.unrated || []).length ? t("Not rated yet: {words}", { words: listOf(f.unrated) }) : ""].filter(Boolean);
  const list = (xs) => listOf((xs || [])) || "—";
  return [t("Proficient or above: {words}", { words: list(f.have) }), t("Familiar: {words}", { words: list(f.working) }), t("Basic: {words}", { words: list(f.cant) }), (f.unrated || []).length ? t("Not rated yet: {words}", { words: list(f.unrated) }) : ""].filter(Boolean);
}

// above the picked roles: whether they can be ranked, and the descriptions being read for it
function rankBar(m, trs) {
  if (m.reading) return h("div", { class: "note-bar", id: "picked-reading" }, h("span", { class: "spin" }),
    h("span", { class: "nb-text" }, t("Reading job descriptions and scoring the roles: {n} of {all}", { n: m.reading.done, all: m.reading.total })),
    !m.reading.stopped && h("button", { class: "btn sm", id: "picked-stop", title: t("The role being read is finished; the rest wait"), onclick: async () => {
      try { await api("POST", "/api/hunt/matches/stop"); H.pickedSig = null; pickedAhead(); } catch (e) { toast(e.message); }
    } }, t("Stop")));
  if (!trs.some((tr) => tr.subset)) return h("div", { class: "note-bar", id: "picked-no-subset" }, icon("sparkle"),
    h("span", { class: "nb-text" }, t("Give a track the resume it goes out with, and its roles are ranked by how well their descriptions fit it.")),
    h("button", { class: "btn sm", onclick: () => editTracks() }, t("Edit tracks")));
  if (!m.unread) return null;
  return h("div", { class: "note-bar", id: "picked-unread" }, icon("file"),
    h("span", { class: "nb-text", title: t("After a scan, the matching roles of the companies it scanned that have no job description read yet are read and scored by themselves (up to 80 a scan, newest first); a score follows your resume and skill levels as they change.") },
      t("{n} matching roles have no job description read yet, so they have no score.", { n: m.unread })),
    h("button", { class: "btn sm", id: "picked-read", onclick: async () => {
      try { await api("POST", "/api/hunt/matches/read"); H.pickedSig = null; pickedAhead(); } catch (e) { toast(e.message); }
    } }, t("Read and score")));
}

// a company's open postings, on its page
function postingsCard(v) {
  const c = v.company;
  const sc = v.scan || {};
  const all = v.postings || [];
  // still listed but probably over (a university's announcement archive keeps every one): folded away, never counted
  const open = all.filter((p) => !p.closed && !p.stale);
  const stale = all.filter((p) => !p.closed && p.stale);
  const closed = all.filter((p) => p.closed);
  const fresh = new Set(sc.new || []);
  const q = (H.pq || "").trim().toLowerCase();
  const showAll = !!H.pall;
  const shown = open.filter((p) => (showAll || inTracks(p)) && postingMatches(p, q, [fresh.has(p.id) && t("new")]));
  // nothing shown because of the search, not the tracks: say that, never "none is in your tracks"
  const searchHid = q && !shown.length && open.some((p) => showAll || inTracks(p));
  const hidden = open.length - open.filter(inTracks).length;
  const limit = H.plimit || 120;
  const busy = scanning(c.id) || sc.running;
  const waiting = !busy && (sc.queued || scanQueued(c.id));
  // running or waiting, the Scan button says it, spinning: a second "Scanning…" beside it would say it twice
  const status = busy || waiting ? null
    // a scan that stopped because it can't read the site records no time: say why, not "not scanned yet"
    : !sc.at && sc.needs === "claude" ? h("span", { class: "fs-status warn" }, icon("alert"), unscannedSay(sc.unrouted, sc.tried))
    : !sc.at && sc.needs === "sites" ? h("span", { class: "fs-status warn" }, icon("alert"), t("No careers site to scan"))
    : !sc.at ? h("span", { class: "muted" }, t("not scanned yet"))
    // read in part (a slow page timed out): what it read is kept, and the bar below says which page didn't
    // with how it read: a route that timed out on a page is still a route, never "not set up"
    : sc.ok && sc.error ? h("span", { class: "fs-status warn", id: "company-read-in-part" }, icon("alert"), missedSay(sc.missed)
      ? t("scanned {when} · {how} · {what}", { when: huntWhen(sc.at), how: howName(sc.how), what: missedSay(sc.missed) })
      : sc.unread
      ? t("scanned {when} · {how} · {n} of {all} pages didn't read; the roles they had last time are kept", { when: huntWhen(sc.at), how: howName(sc.how), n: sc.unread[0], all: sc.unread[1] })
      : t("scanned {when} · {how} · some pages didn't read", { when: huntWhen(sc.at), how: howName(sc.how) }))
    // read, but fewer roles than the site says it has: never shown as a whole read
    : sc.ok && sc.short ? h("span", { class: "fs-status warn", id: "company-read-short" }, icon("alert"),
      t("scanned {when} · {what}", { when: huntWhen(sc.at), what: shortSay(sc.short) }))
    // read, but a site still has no route: the next scan can't read it again, so "scanned" alone would read as set up
    : sc.ok && sc.needs === "claude" ? h("span", { class: "fs-status warn", id: "company-no-route" }, icon("alert"), sc.how === "claude"
      ? t("read by hand by the AI {when} · {what}, so a scan won't update these roles", { when: huntWhen(sc.at), what: unscannedSay(sc.unrouted, sc.tried) })
      : t("scanned {when} · {what}", { when: huntWhen(sc.at), what: unscannedSay(sc.unrouted, sc.tried) }))
    : sc.ok ?h("span", { class: "muted" }, t("scanned {when} · {how}", { when: huntWhen(sc.at), how: howName(sc.how) }))
    : h("span", { class: "fs-status bad" }, icon("alert"), sc.signed_out ? t("The site asks to sign in") : t("The last scan didn't work"));
  const row = (p) => h("div", { class: "post-row" + (p.closed ? " closed" : ""), "data-id": p.id },
    h("div", { class: "pr-main" },
      h("a", { class: "pr-title", href: p.url || null, "data-ext": p.url ? "" : null }, p.title),
      fresh.has(p.id) && !p.stale && h("span", { class: "chip new-chip" }, t("new")),
      huntTracks().length > 1 && trackTags(p),
      p.changed && p.changed.deadline && h("span", { class: "chip", title: p.changed.deadline.join(" → ") }, t("deadline changed")),
      // one line, one separator: the deadline is a part like the others, only coloured when it has passed
      h("span", { class: "pr-meta" }, [p.location, p.category, p.batch && t(BATCH_NAMES[p.batch] || p.batch),
        p.posted && t("posted {date}", { date: p.posted }),
        p.deadline &&h("span", { class: "c-due" + (p.deadline < today() ? " late" : "") }, t("closes {date}", { date: p.deadline }))]
        .filter(Boolean).flatMap((x, i) => (i ? [" · ", x] : [x])))),
    // added already: a tick and where it stands, so it never reads like the "+ Want to apply" next to it
    p.app ? h("button", { class: "btn sm ghost pr-added", title: t("In your applications: open it"), "aria-label": t("In your applications: open it"), onclick: () => openHunt("app", p.app) },
      icon("check"), hChip(((v.applications || []).find((a) => a.id === p.app) || {}).status || "saved"))
      : !p.closed && h("button", { class: "btn sm", title: t("Add it to your applications"), onclick: () => applyPosting(p) }, icon("plus"), t("Want to apply")));
  const search = searchBox("posting-search", H.pq || "", t("Search these roles"), (v) => { H.pq = v; });
  // the head carries the count, when it was read and Scan: all still at hand with the list folded away
  const acts = [status,
    sc.needs === "claude" && h("button", { class: "btn sm", "data-ai": aiKey("learn", [c]), disabled: !ui.chat.available, onclick: () => askLearn([{ ...c, unrouted: sc.unrouted || [] }]),
      title: allTried(sc.unrouted, sc.tried) ? t("The AI tried once and the scan still can't read it; it tries again, told what is still missing")
        : t("The AI reads its site once and records a scan route; after that, scans read it without AI") },
      icon("sparkle"), allTried(sc.unrouted, sc.tried) ? t("Let AI try again") : t("Let AI learn its site")),
    sc.ok && sc.short && h("button", { class: "btn sm", id: "company-fix-short", "data-ai": aiKey("short", [c]), disabled: !ui.chat.available,
      title: t("The AI finds where the rest go missing and fixes the scan route"), onclick: () => askShort(c, sc.short) }, icon("sparkle"), t("Let AI read the rest")),
    !sc.ok && sc.at && sc.how === "route" && h("button", { class: "btn sm", "data-ai": aiKey("learn", [c]), disabled: !ui.chat.available, onclick: () => askLearn([c]) }, icon("sparkle"), t("Ask AI to record the scan route again")),
    busy || waiting ? stoppable({ id: "company-scan" }, busy ? t("Scanning") : t("Waiting"),() => stopScan([c.id]))
      : h("button", { class: "btn sm", id: "company-scan", disabled: sc.needs === "sites",
        title: sc.needs === "sites" ? t("Add a careers site below first") : null,
        onclick: () => scanCompanies([c.id]) }, icon("refresh"), t("Scan"))];
  return card(t("Open roles"), "", [
    busy && scanProgressBlock(c.id, sc.progress),
    sc.error && h("div", { class: "note-bar warn" }, icon("alert"), h("span", { class: "nb-text" }, sc.error),
      sc.signed_out && c.site && h("button", { class: "btn sm", onclick: () => signInMode(c.site) }, icon("user"), t("Sign in to {site}", { site: c.name }))),
    sc.needs === "sites" && h("p", { class: "muted card-p" }, t("No careers site known yet: ask the AI to fill the company in, or type one below.")),
    (v.held_back || []).length > 0 && open.length > 0 && h("div", { class: "note-bar", id: "company-nature-unknown" }, icon("alert"),
      h("span", { class: "nb-text" }, t("This company's nature isn't filled in yet, so some tracks can't judge its roles: {tracks}.",
        { tracks: listOf(v.held_back.map((id) => { const tr = huntTracks().find((x) => x.id === id); return tr ? trackName(tr) : id; })) })),
      h("button", { class: "btn sm", onclick: () => { const el = $("#company-nature-pick"); if (el) { el.scrollIntoView({ block: "center" }); el.click(); } } },
        t("Fill in its nature"))),
    // read fine and found nothing: say so, or an empty card looks like a scan that never ran
    sc.ok && !busy && !open.length && h("p", { class: "muted card-p", id: "company-no-postings" },
      t("Its sites list no open roles right now. If you know they hire, check the addresses under Its careers sites.")),
    open.length > 0 && h("div", { class: "row wrap post-tools" }, search, hidden > 0 && h("button", { class: "btn sm ghost", onclick: () => { H.pall = !H.pall; paintHunt(); } },
      showAll ? t("Only roles in your tracks") : t("Show all ({n} more)", { n: hidden }))),
    shown.length ? h("div", { class: "post-list" }, shown.slice(0, limit).map(row),
      shown.length > limit && h("button", { class: "btn sm ghost", onclick: () => { H.plimit = limit + 200; paintHunt(); } }, t("Show {n} more", { n: Math.min(200, shown.length - limit) })))
      : searchHid ? h("p", { class: "muted card-p", id: "company-search-none" }, t("Nothing matches"))
      : open.length > 0 && h("p", { class: "muted card-p" }, t("None of its roles is in your tracks. Change your tracks, or show all."),
        " ", h("button", { class: "linkish", onclick: () => editTracks() }, t("Edit tracks"))),
    stale.length > 0 && h("details", { class: "post-closed", id: "company-stale", "data-fold": "stale" },
      h("summary", { title: t("Still on its site, but the closing date has passed, or there is none and it was posted over a year ago") },
        icon("down"), t("{n} probably over", { n: stale.length })),
      h("div", { class: "post-list" }, stale.slice(0, 200).map(row))),
    closed.length > 0 && h("details", { class: "post-closed", "data-fold": "closed" }, h("summary", null, icon("down"), t("{n} closed", { n: closed.length })), h("div", { class: "post-list" }, closed.slice(0, 200).map(row))),
  ], { cls: "postings-card", fold: "company-postings", count: open.length || null, actions: acts });
}

// ---- how far a company's scan has got (jobhunt/progress.py), as a download or a CI run says it: the step it is on,
// a bar when the whole is known, the roles read of the list's own count, the time taken and left, and a slow site
// said as slow and asked again, never a spinner alone (2026-11-17). Its own "scan-progress" event repaints
// only this block, in place: typing in the page and its scroll are left as they are
H.progress = {};
const systemName = (id) => ({ beisen: t("Beisen"), feishu: t("Feishu"), "feishu-jobs": t("Feishu"), hotjob: t("HotJob"),
  alitalent: t("Alibaba"), alibaba: t("Alibaba"), iguopin: t("Guopin"), mokahr: t("Moka"), tencent: t("Tencent"),
  bytedance: t("ByteDance"), meituan: t("Meituan") })[id] || "";
// a system as the directory or the AI wrote it ("own site" is the value the AI is told to write, jobhunt/prompts.py), in the interface's language
const systemSaid = (s) => ({ 自建: t("Built by the company"), 北森: t("Beisen"), 飞书: t("Feishu"), 国聘: t("Guopin"), 阿里系: t("Alibaba"),
  前程无忧: t("51job"), 智联: t("Zhaopin") })[s] || s.replace(/^own site\b/i, t("Built by the company"));
function scanProgressOf(cid, seed) {
  return cid in H.progress ? H.progress[cid] : seed || ((H.data && H.data.scan.progress) || {})[cid] || null;
}
function spanOf(sec) {
  sec = Math.max(0, Math.round(sec));
  return sec < 60 ? t("{s} s", { s: sec }) : t("{m} min {s} s", { m: Math.floor(sec / 60), s: sec % 60 });
}
function aboutLeft(sec) {   // rounded as a download says it: to ten seconds, then to whole minutes
  return sec < 60 ? t("{s} s", { s: Math.max(10, Math.ceil(sec / 10) * 10) }) : t("{m} min", { m: Math.ceil(sec / 60) });
}
function scanSiteLine(s) {
  const sys = systemName(s.system);
  const at = { host: s.host, system: sys, n: Math.min(s.done + 1, s.pages), pages: s.pages };
  const over = s.pages > 0 && s.done >= s.pages;
  const say = over ? (sys ? t("Finished reading {host} ({system})", at) : t("Finished reading {host}", at))
    : s.system === "route" ? (s.pages > 1 ? t("Reading {host} by its recorded route: page {n} of {pages}", at) : t("Reading {host} by its recorded route", at))
    : !s.pages ? (sys ? t("Connecting to {host} ({system})", at) : t("Connecting to {host}", at))
    : s.pages > 1 ? (sys ? t("Reading {host} ({system}): page {n} of {pages}", at) : t("Reading {host}: page {n} of {pages}", at))
    : sys ? t("Reading {host} ({system})", at) : t("Reading {host}", at);
  const rows = s.total ? t("{n} of {total} roles read", { n: Math.min(s.rows, s.total), total: s.total })
    : s.rows ? t("{n} role read", { n: s.rows }, "{n} roles read") : "";
  return h("div", { class: "sp-site" + (over ? " over" : "") },
    // no spinner of its own: the Scan button spins for this one piece of work
    h("div", { class: "sp-line" }, h("span", { class: "sp-say" }, say),
      rows && h("span", { class: "sp-rows" }, rows)),
    s.pages > 1 && h("div", { class: "sp-bar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(s.pages), "aria-valuenow": String(s.done) },
      h("div", { class: "sp-fill", style: `width: ${Math.round((100 * Math.min(s.done, s.pages)) / s.pages)}%` })));
}
function scanTimes(p) {
  const took = Date.now() / 1000 - p.started;
  const sites = p.sites || [];
  const pages = sites.reduce((n, s) => n + s.pages, 0), done = sites.reduce((n, s) => n + Math.min(s.done, s.pages), 0);
  // what is left, only once two pages have come and the pages to read are known: a guess off one page is no guess
  const first = Math.min(...sites.map((s) => s.started).filter(Boolean), p.started);
  const left = done >= 2 && pages > done ? ((Date.now() / 1000 - first) / done) * (pages - done) : null;
  return [t("Elapsed {time}", { time: spanOf(took) }), left != null && t("About {time} left", { time: aboutLeft(left) })].filter(Boolean).join(" · ");
}
function scanProgressBlock(cid, seed) {
  const p = scanProgressOf(cid, seed);
  const sites = (p && p.sites) || [];
  const slow = sites.find((s) => s.again && !(s.pages > 0 && s.done >= s.pages));
  return h("div", { class: "scan-prog", "data-scan-prog": cid, "aria-live": "polite" },
    sites.length ? sites.map(scanSiteLine)
      : h("div", { class: "sp-site" }, h("div", { class: "sp-line" }, h("span", { class: "sp-say" }, t("Preparing the scan")))),
    slow && h("div", { class: "sp-slow" }, icon("clock"), t("{host} is responding slowly; request sent again (attempt {n})", { host: slow.host, n: slow.again })),
    p && p.started && h("div", { class: "sp-time" }, scanTimes(p)));
}
function repaintScanProgress() {
  for (const el of document.querySelectorAll("[data-scan-prog]")) {
    const cid = el.getAttribute("data-scan-prog");
    if (scanProgressOf(cid)) el.replaceWith(scanProgressBlock(cid));
  }
}
// the time taken goes on between two pages: said again each second while a block is on the page
function tickScanTimes() {
  for (const el of document.querySelectorAll("[data-scan-prog] .sp-time")) {
    const p = scanProgressOf(el.closest("[data-scan-prog]").getAttribute("data-scan-prog"));
    if (p && p.started) el.textContent = scanTimes(p);
  }
}

const BATCH_NAMES = { campus: "Campus", intern: "Internship", social: "Experienced", other: "Other" };
// ---- what kind of employer a company is (jobhunt/natures.py): the kinds every country has, and each country's
// own (央企, the APS…), grouped by country. The countries in the user's profile come first; a company's nature is
// picked from those countries' groups and the kinds every country has (2026-11-14), the tracks' editor keeps the
// others a click away
const NAT = () => (H.data && H.data.natures) || { kinds: [], subtypes: [], work: {} };
function natureName(id) {
  const n = NAT();
  const x = n.kinds.find((k) => k.id === id) || n.subtypes.find((s) => s.id === id);
  return x ? x.name : id || "";
}
function natureCountries(extra = "") {
  const w = NAT().work || {};
  return [...new Set([...(w.rights || []).map((r) => r.country), extra].filter(Boolean))];
}
// [{value, label, group, more}]: the user's countries' own kinds, the kinds of every country, then other countries'
// (`more`)
function natureOptions(extra = "") {
  const n = NAT(), first = natureCountries(extra), by = new Map();
  for (const s of n.subtypes) { if (!by.has(s.country)) by.set(s.country, []); by.get(s.country).push(s); }
  const own = (cc, more) => (by.get(cc) || []).map((s) => ({ value: s.id, label: s.name, group: s.country_name, cls: "s-plain", more }));
  return [...first.flatMap((cc) => own(cc, false)),
    ...n.kinds.map((k) => ({ value: k.id, label: k.name, group: t("Every country"), cls: "s-plain", more: false })),
    ...[...by.keys()].filter((cc) => !first.includes(cc)).flatMap((cc) => own(cc, true))];
}
// a company's: the kinds of its own country when that country has a list (a Chinese company is never offered the
// APS), else those of each country in the user's profile; then the kinds every country has, less those each shown
// country already names its own way (民企 is "Private company" in China: offered once, 2026-11-14). A country
// whose list leaves kinds out (Australia names no private company) keeps them from the common group. What the
// company has now is always offered.
function companyNatureOptions(c = {}) {
  const n = NAT(), by = new Map();
  for (const s of n.subtypes) { if (!by.has(s.country)) by.set(s.country, []); by.get(s.country).push(s); }
  const shown = c.country && by.has(c.country) ? [c.country] : natureCountries().filter((cc) => by.has(cc));
  const covered = (k) => shown.length > 0 && shown.every((cc) => by.get(cc).some((s) => s.kind === k));
  const out = [
    ...shown.flatMap((cc) => by.get(cc).map((s) => ({ value: s.id, label: s.name, group: s.country_name, cls: "s-plain" }))),
    ...n.kinds.filter((k) => !covered(k.id)).map((k) => ({ value: k.id, label: k.name, group: shown.length ? t("Other kinds") : t("Every country"), cls: "s-plain" }))];
  if (c.nature && !out.some((o) => o.value === c.nature)) {
    const o = natureOptions().find((x) => x.value === c.nature);
    if (o) out.push({ ...o, more: false });
  }
  return out;
}
// what an employer asks that the user's profile says they don't have (jobhunt/natures.py short_of)
function shortOfText(c) {
  const cc = c.country_name || c.country || "";
  return c.short_of === "citizen" ? t("Takes citizens of {country} only", { country: cc })
    : c.short_of === "resident" ? t("Takes citizens or permanent residents of {country} only", { country: cc })
    : c.short_of === "work" ? t("Needs the right to work in {country}", { country: cc }) : "";
}
// the sites a scan read nothing of, or only some pages of, by name: "join.huolala.cn wasn't read this time"
function missedSay(missed) {
  const of = (w) => listOf(Object.entries(missed || {}).filter(([, x]) => x === w).map(([u]) => siteName(u)));
  return [of("refused") && t("{sites} refused access this time; the next scan tries again", { sites: of("refused") }),
    of("unreached") && t("{sites} didn't connect this time; the next scan tries again", { sites: of("unreached") }),
    of("none") && t("{sites} wasn't read this time", { sites: of("none") }),
    of("part") && t("some pages of {sites} didn't read", { sites: of("part") })].filter(Boolean).join(" · ");
}

function howName(how) {
  return String(how || "").split("+").map((x) => (x === "route" ? t("its recorded route") : x === "claude" ? t("read by AI")
    : x === "beisen" ? t("北森's job list") : x === "feishu" ? t("Feishu's job list") : x === "hotjob" ? t("HotJob's job list")
    : x === "alitalent" ? t("阿里's talent sites' job list")
    : x === "none" ? t("no site lists roles (verified by the AI)")
    : x)).join(" + ");
}

async function applyPosting(p) {
  try {
    const v = await api("POST", `/api/hunt/postings/${encodeURIComponent(p.id)}/apply`);
    await loadHunt({ quiet: true });
    // chosen: the AI reads it against the resume now (the rules' score was the first look); without an agent the
    // role page's Fit card still has the rules' score and the button for later
    if (ui.chat.available) {
      const c = (H.data.companies || []).find((x) => x.id === v.application.company);
      if (c) askFit(v.application, c);
    }
    toast((v.reading || {}).running ? t("Added to your applications: {role}. Its description is being read from its page.", { role: v.application.role })
      : t("Added to your applications: {role}", { role: v.application.role }),
    { ms: 6000, action: { label: t("Open"), fn: () => openHunt("app", v.application.id) } });
  } catch (e) { toast(e.message); }
}

// a role as a chip, like a relation in a table: it opens the role
function roleChip(a) {
  return h("button", { class: "role-chip s-" + a.status, title: huntState(a.status), onclick: () => openHunt("app", a.id) },
    huntMark(a.status), h("span", { class: "rc-name" }, a.role));
}

function companyProps() {
  const text = (key, label, width, extra = {}) => ({ key, label, type: "text", width, get: (c) => c[key] || "", set: (c, v) => cellCompany(c, { [key]: v }), ...extra });
  return [
    { key: "name", label: t("Company"), type: "title", width: 230, get: (c) => c.name,
      render: (c) => h("span", { class: "co-name" }, companyLogo(c, "", true),
        h("span", { class: "co-text" }, h("span", { class: "c-main-name" }, c.name),
          (c.aliases || []).length > 0 && h("span", { class: "c-alias" }, c.aliases.join(" · ")))) },
    // its industries as chips, its business in words under them; grouped by the main one
    { key: "industry", label: t("Industry"), type: "custom", width: 190, min: 140, group: true, get: (c) => (c.industries || []).map(industryName)[0] || "",
      text: (c) => [...(c.industries || []).map(industryName), c.industry || ""].join(" "),
      render: (c) => h("div", { class: "ind-cell" }, (c.industries || []).length > 0 && industryChips(c.industries), c.industry && h("span", { class: "ind-words dbv-long" }, c.industry)),
      edit: (td, c) => pickIndustries(td, c, (v) => cellCompany(c, { industries: v })) },
    // not filled in: an empty cell (no chip on most of the rows); "No Nature" when grouped, "is empty" when filtered
    { key: "nature", label: t("Nature"), type: "select", width: 190, get: (c) => c.nature || "", options: (c) => (c ? companyNatureOptions(c) : natureOptions()),   // without a row: every one (filters, sorting)
      set: (c, v) => cellCompany(c, { nature: v }) },
    { key: "strength", label: t("Strength"), type: "custom", width: 230, min: 160, get: (c) => strengthWords(c),
      render: (c) => strengthCell(c.facts) || h("span", { class: "dbv-long" }, c.strength || "") },
    // in the user's own words, typed in the cell as before industries and strength were structured (2026-12-22)
    { key: "business", label: t("Business"), type: "text", width: 200, hidden: true, get: (c) => c.industry || "", set: (c, v) => cellCompany(c, { industry: v }) },
    { key: "strength_notes", label: t("Other notes on its strength"), type: "text", width: 200, hidden: true, get: (c) => c.strength || "", set: (c, v) => cellCompany(c, { strength: v }) },
    { key: "size", label: t("Notes on its size"), type: "text", width: 160, hidden: true, get: (c) => c.size || "", set: (c, v) => cellCompany(c, { size: v }) },
    { key: "roles", label: t("Roles"), type: "relation", width: 300, get: (c) => (c.apps || []).map((a) => a.role),
      // a scan going on comes first: the chips after it may be cut off at the cell's edge
      render: (c) => h("div", { class: "role-chips" },
        scanning(c.id) ? h("span", { class: "scan-chip" }, h("span", { class: "spin" }), t("Scanning"))
          : scanQueued(c.id) && h("span", { class: "scan-chip c-muted" }, t("Waiting")),
        (c.apps || []).map(roleChip), openChip(c), openChip(c) && !scanning(c.id) && scanGap(c),
        !scanning(c.id) && !scanQueued(c.id) && !(c.apps || []).length && !openChip(c) && (scanTrouble(c) || h("span", { class: "c-muted" }, t("none yet")))) },
    placesProp("places", t("Hires in"), (c, v) => cellCompany(c, { places: v })),
    { key: "hq", label: t("Headquarters"), type: "custom", width: 130, hidden: true, group: true, get: (c) => (c.hq ? placeName(c.hq) : ""),
      render: (c) => c.hq ? placeChip(c.hq) : "",
      edit: (td, c) => {
        let next;
        const ed = placesEditor(c.hq ? [c.hq] : [], (v) => { next = v; }, { single: true });
        openFloat(td, h("div", { class: "menu dbv-pop pl-pop" }, ed), { minWidth: Math.max(td.offsetWidth, 360), focus: ed.querySelector(".pl-input"),
          onClose: () => { if (next) cellCompany(c, { hq: next[0] || "" }); dbvAfterClose(); } });
      } },
    // the points of its strength on their own: to sort, filter and group by
    { key: "listed", label: t("Listing status"), type: "select", width: 110, hidden: true, get: (c) => (c.facts || {}).listed || "",
      options: () => [{ value: "yes", label: t("Listed"), cls: "s-plain" }, { value: "no", label: t("Not listed"), cls: "s-plain" }],
      set: (c, v) => cellCompany(c, { facts: { listed: v } }) },
    ...["employees", "cap", "revenue", "profit"].map((k) => ({ key: "fact_" + k, label: t(POINT_NAMES[k]), type: "custom", width: 130, hidden: true,
      get: (c) => pointText(c.facts || {}, k), sort: (c) => { const v = (c.facts || {})[k]; return !v ? null : k === "employees" ? v.value : usdRoughly(v); } })),
    text("site", t("Careers site"), 220, { hidden: true }),
    // the 网申 profile on the company's careers site, as the user goes through it: kept → its page under Job sites;
    // an address but no copy yet → set it up in one click; no address → the company's page, where it goes
    { key: "profile", label: t("Application profile"), type: "custom", width: 160, group: true,
      get: (c) => { const s = companySite(c.id); return s ? siteState(s) || t("In step") : c.site ? t("Not set up") : t("No careers site address"); },
      render: (c) => {
        const s = companySite(c.id);
        const go = (fn) => (e) => { e.stopPropagation(); fn(); };
        if (s) return h("button", { class: "linkish" + (s.signed_out || s.check_error ? " warn" : ""), title: t("Open the application profile on {company}'s careers site", { company: c.name }),
          onclick: go(() => openHunt("platform", s.id, { tab: "platforms" })) }, siteState(s) || t("In step"));
        if (c.site) return h("button", { class: "linkish co-setup", title: t("Keep a copy of your profile on {company}'s careers site and fill it from your resume", { company: c.name }),
          onclick: go(() => addCompanySite(c, { tab: "platforms" })) }, icon("plus"), t("Set up"));
        return h("button", { class: "linkish co-setup", title: t("Give {company}'s careers site address on its page first", { company: c.name }),
          onclick: go(() => openHunt("company", c.id)) }, t("Add the address"));
      } },
    text("note", t("Notes"), 220, { hidden: true }),
  ];
}

function companiesTable() {
  const d = H.data;
  if (!F.sites) loadFill();   // the "Application profile" column; the page repaints once they are in
  const shown = d.companies.filter((c) => matches(c.name, (c.aliases || []).join(" "), (c.industries || []).map(industryName).join(" "), c.industry, natureName(c.nature), strengthWords(c), c.note, c.hq ? placeName(c.hq) : "", ...(c.places || []).map(placeText)));
  return [
    h("div", { class: "hunt-head" }, h("h1", null, t("Companies")),
      h("p", null, t("What each company is and how it is doing, your notes, and its own careers site: one profile there, several roles in your order of preference."))),
    tableTools(h("button", { class: "btn sm primary", id: "hunt-new-company", onclick: () => newCompany() }, icon("plus"), t("Add a company")), linkButton(),
      h("button", { class: "btn sm", id: "hunt-directory", title: t("Employers that hire graduates, to add to your companies"),
        onclick: () => openHunt("directory", "all") }, icon("layers"), t("Employer directory")),
      d.companies.length > 0 && scanAllButton(),
      d.companies.length > 0 && h("button", { class: "btn sm", id: "hunt-history", onclick: () => historyModal() }, icon("history"), t("What the AI changed"))),
    d.companies.length > 0 && scanNews(),
    d.companies.length > 0 && reportBar(),
    languagesBar(d.companies),
    dbView({ table: "companies", props: companyProps(), rows: shown, rowId: (c) => c.id, open: (c) => openHunt("company", c.id),
      rowMenu: (c) => [
        c.site && { label: t("Open its site"), icon: "external", onClick: () => openInBrowser(c.site) },
        c.site && { label: t("Open it in Resume Studio's browser"), icon: "globe", onClick: () => openOnSite(c.site) },
        "sep",
        { label: t("Delete this company"), icon: "trash", danger: true,
          onClick: () => deleteCompany(c, d.applications.filter((a) => a.company === c.id).length) }],
      defaults: [{ id: "v1", src: "All companies", name: t("All companies") }, { id: "v2", src: "Map", name: t("Map"), layout: "map" }], repaint: paintHunt,
      located: companyLocated, pin: pinPlace, sub: (c) => listOf((c.industries || []).map(industryName)) || c.industry || "",
      empty: !d.companies.length
        ? h("div", null, h("div", { class: "t" }, t("No companies yet")), h("p", null, t("Add the companies you're applying to; the AI can tell you about each one.")))
        : t("Nothing matches") }),
  ];
}

// recruiting systems several companies' AI-recorded routes call, offered to the user to report to the developer, so a
// built-in scan gets written for everyone (jobhunt/report.py). Asked once a minute at most; nothing goes out unless
// the user sends it: an issue filled in on GitHub, or the text copied
let REPORT = { at: 0, data: null, busy: false };
function reportBar() {
  if (!REPORT.busy && Date.now() - REPORT.at > 60000) {
    REPORT.busy = true;
    // repainted only when what it offers changed: every minute's look repainted the page (and drew the tables anew)
    api("GET", "/api/hunt/report").then((r) => {
      const was = JSON.stringify((REPORT.data && REPORT.data.items) || []);
      REPORT = { at: Date.now(), data: r, busy: false };
      if (JSON.stringify(r.items || []) === was) return;
      if (H.tab === "companies" && !H.page) paintHunt();
      else HUNT_KEPT.delete("table:companies");   // it shows on the companies' table only: drawn anew when that is shown
    })
      .catch(() => { REPORT = { ...REPORT, at: Date.now(), busy: false }; });
  }
  const items = (REPORT.data && REPORT.data.items) || [];
  if (!items.length) return null;
  const done = async (how) => {
    try { REPORT = { at: Date.now(), data: await api("POST", "/api/hunt/report", { keys: items.map((x) => x.key), how }), busy: false }; }
    catch (e) { toast(e.message); return; }
    paintHunt();
  };
  return h("div", { class: "note-bar", id: "hunt-report" }, icon("bolt"), h("span", { class: "nb-text" },
    t("{n} recruiting system has no built-in scan yet: the AI has to learn each company on it one at a time. Reported to the developer, it can get one, and companies on it are then read by code alone, with no AI to learn them first.",
      { n: items.length }, "{n} recruiting systems have no built-in scan yet: the AI has to learn each company on them one at a time. Reported to the developer, they can get one, and companies on them are then read by code alone, with no AI to learn them first.")),
    h("button", { class: "btn sm", id: "hunt-report-open", onclick: () => reportModal(items, done) }, t("Review and report")),
    h("button", { class: "btn sm ghost", id: "hunt-report-ignore", title: t("Don't offer these systems again"),
      onclick: async () => { await done("ignored"); toast(t("These systems won't be offered again")); } }, t("Ignore")));
}

async function reportModal(items, done) {
  const text = REPORT.data.text, url = REPORT.data.issue_url;
  let copied = false;
  const copy = h("button", { class: "btn sm", id: "report-copy", onclick: async () => {
    try { await navigator.clipboard.writeText(text); } catch (_) { toast(t("Couldn't copy: select the text and copy it")); return; }
    copied = true; toast(t("Copied"), { ms: 1200 });
  } }, icon("clipboard"), t("Copy text"));
  const body = h("div", { class: "report-body" },
    h("p", null, t("This is everything that would be sent: the API paths and shared hosts that the routes of two or more of your companies call, and how many companies use them. No company names, notes or account details.")),
    h("pre", { class: "report-text", tabindex: "0" }, text),
    h("div", { class: "report-alt" }, h("span", { class: "muted" }, t("Submitting needs a GitHub account. Without one, copy the text and send it any way you like.")), copy));
  const ok = await modal({ title: t("Report recruiting systems to the developer"), message: body, ok: t("Submit on GitHub") });
  if (ok) {
    try { await api("POST", "/api/open", { url }); } catch (e) { toast(e.message); return; }
    await done("issue");
    toast(t("GitHub opened in your browser: submit the issue there"));
  } else if (copied) await done("copied");
}

// the Job sites table's first view, as it was named in each interface language before it held companies' sites too
const OLD_ALL_PLATFORMS = new Set(["All platforms", "全部平台", "すべての求人サイト", "전체 플랫폼", "Alle Plattformen", "Toutes les plateformes", "Todas las plataformas"]);
// Every site the user keeps a profile on: the job platforms (LinkedIn, BOSS直聘…) and the companies' own careers
// sites (网申), told apart by their Type, so the table holds three sites or three hundred (2026-11-15)
function platformsTable() {
  if (!F.sites) {
    if (F.error) return loadFailed(F.error, loadFill);
    loadFill();
    return h("div", { class: "muted" }, t("Loading…"));
  }
  const sites = F.sites;
  const apps = (H.data && H.data.applications) || [];
  const companies = Object.fromEntries(((H.data && H.data.companies) || []).map((c) => [c.id, c]));
  const host = (s) => (s.home || "").replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "");
  // a check that didn't finish comes first: "Not read yet" or "In step" would hide it
  const profile = (s) => s.check_error ? "failed" : !s.synced_at ? "unread" : s.conflicts ? "conflicts" : s.changes ? "changes" : "step";
  const PROFILE = { failed: t("The last check didn't finish."), unread: t("Not read yet"), conflicts: t("Has conflicts"), changes: t("Changes to push"), step: t("In step") };
  const profileSaid = (s) => (s.check_error ? PROFILE.failed : !s.synced_at ? PROFILE.unread : s.conflicts ? t("{n} conflict", { n: s.conflicts }, "{n} conflicts")
    : s.changes ? t("{n} change to push", { n: s.changes }, "{n} changes to push") : PROFILE.step);
  const KIND = { platform: t("Job platform"), company: t("Company careers site") };
  const kind = (s) => (s.kind === "company" ? "company" : "platform");
  const nApps = (s) => apps.filter((a) => (s.kind === "company" ? a.company === s.company : a.channel === "platform" && a.platform === s.id)).length;
  // the first view was named "All platforms" when it was made; it lists every site now, so its old name goes, and
  // it is grouped by Type once (platforms, then companies' sites); a grouping the user changes after that stays
  const first = DBV.tables && DBV.tables.platforms && DBV.tables.platforms.views.find((v) => v.id === "v1");
  if (first && OLD_ALL_PLATFORMS.has(first.name)) first.name = t("All sites");
  if (first && !first.by_type) { first.by_type = true; if (!first.group) first.group = "kind"; dbvSave("platforms", null); }
  const props = [
    { key: "name", label: t("Site"), type: "title", width: 220, get: (s) => s.name,
      render: (s) => h("span", { class: "co-name" }, companyLogo(s.kind === "company" ? companies[s.company] || s : s, "", true),
        h("span", { class: "co-text" }, h("span", { class: "c-main-name" }, s.name), h("span", { class: "c-alias" }, host(s)))) },
    { key: "kind", label: t("Type"), type: "custom", width: 130, group: true, get: (s) => KIND[kind(s)],
      // a company's site leads to its company: the company table's row and this one are the same 网申
      render: (s) => s.kind === "company" && companies[s.company]
        ? h("button", { class: "linkish", title: t("Open {company}", { company: companies[s.company].name }),
          onclick: (e) => { e.stopPropagation(); openHunt("company", s.company); } }, KIND.company)
        : h("span", { class: "c-muted" }, KIND[kind(s)]) },
    { key: "profile", label: t("Profile status"), type: "custom", width: 180, group: true, get: (s) => PROFILE[profile(s)], text: profileSaid,
      render: (s) => s.check_error ? h("span", { class: "fs-status bad" }, icon("alert"), PROFILE.failed) : h("span", { class: "c-muted" }, profileSaid(s)) },
    { key: "signin", label: t("Sign-in"), type: "custom", width: 130, get: (s) => (s.signed_out ? t("Sign in") : s.synced_at ? t("Signed in") : ""),
      render: (s) => s.signed_out ? h("span", { class: "state-chip s-warn" }, t("Sign in")) : h("span", { class: "c-muted" }, s.synced_at ? t("Signed in") : "") },
    { key: "apps", label: t("Applications"), type: "custom", width: 120, get: (s) => nApps(s) || "", render: (s) => h("span", { class: "c-muted" }, String(nApps(s) || "")) },
    { key: "checked", label: t("Last checked"), type: "custom", width: 140, get: (s) => s.synced_at || "", text: (s) => (s.synced_at ? relTime(s.synced_at) : ""), render: (s) => h("span", { class: "c-muted" }, s.synced_at ? relTime(s.synced_at) : "") },
  ];
  return [
    h("div", { class: "hunt-head" }, h("h1", null, t("Job sites")),
      h("p", null, t("Your profiles on job platforms and on companies' careers sites (网申). Resume Studio keeps a copy of each, in step with the site: open one to see it field by field."))),
    // with no sites the card below is the start, its known sites one click each: the toolbar doesn't compete with it
    tableTools(h("button", { class: "btn sm" + (sites.length ? " primary" : ""), id: "hunt-new-platform", onclick: () => siteDialog(null) }, icon("plus"), t("Add a platform")),
      addCompanySitePick(Object.values(companies))),
    sites.length ? dbView({ table: "platforms", props, rows: sites.filter((s) => matches(s.name, s.home)), rowId: (s) => s.id,
      open: (s) => openHunt("platform", s.id, { tab: "platforms" }), defaults: [{ id: "v1", src: "All sites", name: t("All sites"), group: "kind", by_type: true }], repaint: paintHunt, empty: t("Nothing matches") }) : noSitesCard(),
  ];
}

// Add a company's careers site from Job sites: the companies without one, searchable; one with no address yet
// opens its page, where the address goes
function addCompanySitePick(companies) {
  const open = companies.filter((c) => !companySite(c.id)).sort((a, b) => (b.site ? 1 : 0) - (a.site ? 1 : 0));
  if (!open.length) return null;
  const pick = uiSelect({ id: "hunt-new-company-site", cls: "hunt-add-pick", placeholder: t("Add a company's careers site"), search: true,
    label: t("Add a company's careers site"), searchPlaceholder: t("Search companies"),
    options: open.map((c) => ({ value: c.id, label: c.name, hint: c.site ? (c.site || "").replace(/^https?:\/\/(www\.)?/, "").split("/")[0] : t("No careers site address"),
      group: c.site ? t("Has a careers site address") : t("Address not given yet") })),
    onChange: (id) => { const c = companies.find((x) => x.id === id); if (c.site) addCompanySite(c, { tab: "platforms" }); else openHunt("company", c.id); } });
  pick.el.prepend(icon("plus"));   // reads like the Add button beside it
  return pick.el;
}

// ================================================================ a small form dialog (several fields, nothing saved before OK)
// `onOk(values, m)`, when given, saves while the form stays open: m.close(result), m.notice(node, next) shows something
// above the buttons (cleared when a field changes), m.retry(extra) runs onOk again with more values. A notice that
// stops OK from going through says what OK does now, `next` = {label, run}: the main button takes that label and
// action, so it is never a button that does nothing (2026-11-04: "Add" kept failing, the way on was a small
// button inside the notice). Changing a field puts OK back.
function formModal({ title, message = "", fields, ok = t("OK"), onOk = null }) {
  return new Promise((resolve) => {
    const root = $("#modal-root");
    const inputs = {};
    const slot = h("div", { class: "fm-notice-slot" });
    let busy = false;
    let next = null;
    let since = 0;
    const okBtn = h("button", { class: "btn primary", onclick: () => done() }, ok);
    const notice = (node, nx = null) => {
      slot.replaceChildren(node);
      next = nx;
      since = Date.now();
      okBtn.textContent = nx ? nx.label : ok;
    };
    const reset = () => { if (slot.firstChild || next) { slot.replaceChildren(); next = null; okBtn.textContent = ok; } };
    const close = (val) => { root.replaceChildren(); document.removeEventListener("keydown", onKey, true); resolve(val); };
    const run = async (out) => {
      if (busy) return;
      busy = true;
      try { await onOk(out, { close, notice, retry: (extra) => run({ ...out, ...extra }) }); }
      finally { busy = false; }
    };
    const done = () => {
      // the click that brought the notice is not also its answer: a double-click on Add doesn't add anyway
      if (next) { if (Date.now() - since > 400) next.run(); return; }
      const out = Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.value.trim()]));
      const missing = fields.find((f) => f.required && !out[f.key]);
      if (missing) { inputs[missing.key].focus(); return; }
      if (onOk) run(out); else close(out);
    };
    const suggests = [];
    const onKey = (e) => {
      const open = suggests.find((s) => !s.hidden);
      if (e.key === "Escape") { e.stopPropagation(); if (open) { open.hidden = true; return; } close(null); }
      if (e.key === "Enter" && dialogButton(e)) return;   // the button in focus does its own work (Cancel, an option, "Open …")
      if (e.key === "Enter" && !e.isComposing && e.target.tagName !== "TEXTAREA") { e.preventDefault(); done(); }
    };
    document.addEventListener("keydown", onKey, true);
    // a field with known values (the companies) suggests them as you type: our own list, never a native one
    const suggest = (f, input) => {
      const box = h("div", { class: "listbox fm-suggest", role: "listbox", id: "fm-" + f.key + "-list", "aria-label": f.label, hidden: true });
      const paint = () => {
        const q = input.value.trim().toLowerCase();
        const hits = f.list.filter((x) => x.toLowerCase() !== q && (!q || x.toLowerCase().includes(q))).slice(0, 8);
        box.replaceChildren(...hits.map((x) => h("button", { type: "button", role: "option", class: "lb-opt", tabindex: "-1",
          onmousedown: (e) => e.preventDefault(), onclick: () => { input.value = x; box.hidden = true; input.focus(); } }, x)));
        box.hidden = !hits.length;
      };
      input.setAttribute("role", "combobox");
      input.setAttribute("aria-autocomplete", "list");
      input.setAttribute("aria-controls", box.id);
      input.addEventListener("input", paint);   // only while typing (or ↓): a dialog that just opened still closes with one Esc
      input.addEventListener("blur", () => setTimeout(() => { if (!box.contains(document.activeElement)) box.hidden = true; }, 0));
      input.addEventListener("keydown", (e) => {
        if (e.key !== "ArrowDown") return;
        if (box.hidden) paint();
        const first = !box.hidden && box.querySelector(".lb-opt");
        if (first) { e.preventDefault(); first.focus(); }
      });
      box.addEventListener("keydown", (e) => { menuKeys(e, box, ".lb-opt"); if (e.key === "Tab") box.hidden = true; });
      box.addEventListener("focusout", () => setTimeout(() => { if (!box.contains(document.activeElement) && document.activeElement !== input) box.hidden = true; }, 0));
      suggests.push(box);
      return box;
    };
    const rows = fields.map((f) => {
      inputs[f.key] = h("input", { id: "fm-" + f.key, value: f.value || "", placeholder: f.placeholder || "", spellcheck: "false", autocomplete: "off",
        maxlength: f.max, oninput: reset });
      return h("div", { class: "field" + (f.list && f.list.length ? " fm-combo" : "") }, h("label", { for: "fm-" + f.key }, f.label, f.hint && h("span", { class: "hint" }, f.hint)), inputs[f.key],
        f.list && f.list.length > 0 && suggest(f, inputs[f.key]));
    });
    root.replaceChildren(h("div", { class: "modal-back", onmousedown: besideDialog(() => close(null)) },
      h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title },
        h("h3", null, title), message && h("p", null, message), rows, slot,
        h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => close(null) }, t("Cancel")),
          okBtn))));
    setTimeout(() => (inputs[fields.find((f) => !f.value)?.key || fields[0].key]).focus(), 0);
  });
}

async function newCompany(name = "") {
  const made = await formModal({ title: t("Add a company"), ok: t("Add"), fields: [
    { key: "name", label: t("Company"), value: name, required: true, placeholder: t("e.g. 星河科技") },
    { key: "site", label: t("Careers site"), hint: t("optional: the AI finds it"), placeholder: "https://careers.example.com/campus" }],
    onOk: async (f, m) => {
      try { m.close((await api("POST", "/api/hunt/companies", f)).company); }
      catch (e) {
        if (!sameCompany(e, f.name, m, { label: (c) => t("Open {company}", { company: c.name }), pick: (c) => { m.close(null); openHunt("company", c.id); } })) toast(e.message);
      }
    } });
  if (!made) return null;
  // the chat starts at once, the table and the company's page load beside it (2026-11-08: the chat took
  // seconds to show up); the prompt names the company, so it needs nothing the table brings
  askFill([made], { adding: true });
  await loadHunt({ quiet: true });
  await openHunt("company", made.id);
  return made;
}

// a new company's name that is on the list already (by its name or an alias) or close to one: the form says
// which, and the user picks it or says it is another company (a region's arm, 麦当劳中国, never asks: store.py)
function sameCompany(e, name, m, { label, pick }) {
  if (e.status !== 409 || !e.data) return false;
  const { same, close } = e.data;
  const when = (c) => (c.created ? t("added {date}", { date: c.created.slice(0, 10) }) : "");
  const row = (c) => h("li", null, h("span", { class: "fm-same-name" }, c.name, c.aliases.length ? h("span", { class: "hint" }, " · " + listOf(c.aliases)) : null),
    h("span", { class: "hint" }, when(c)), h("button", { class: "btn sm", type: "button", onclick: () => pick(c) }, label(c)));
  // the main button goes on: "Add anyway" when it may be another company; the company itself when it is that one
  m.notice(h("div", { class: "fm-notice", role: "alert" },
    h("p", null, same ? t("“{name}” is already on the list:", { name }) : t("“{name}” may be a company you already added:", { name })),
    h("ul", { class: "fm-same" }, ...(same ? [same] : close).map(row)),
    !same && h("p", { class: "fm-notice-hint" }, t("If it's another company, add it anyway."))),
    same ? { label: label(same), run: () => pick(same) } : { label: t("Add anyway"), run: () => m.retry({ different: true }) });
  return true;
}

// a posting's link: Claude reads it and fills in the company (new or known) and the role (docs/JOB_HUNT.md, 2026-10-18)
// ---- what the AI changed, each undoable (jobhunt/history.py) ----
const CHANGE_FIELDS = {
  name: "Name", aliases: "Also called", industries: "Industry", industry: "Business", nature: "Nature", facts: "Strength", strength: "Other notes on its strength", hq: "Headquarters", places: "Hires in",
  size: "Size", site: "Careers site", sites: "Careers sites", homepage: "Homepage", logo_file: "Logo", logo: "Logo", about: "What it is",
  sources: "Sources", note: "Notes", account: "Account", subset: "Subset", role: "Role", url: "Link", status: "Status",
  referral: "Referral code", schedule: "Interviews and tests", apply_by: "Apply by", order: "Choice", jd: "JD",
  applied: "Applied on", channel: "How it goes in", platform: "Platform", sent: "Resume sent", batch: "Hiring round",
};
const CHANGE_CMDS = {
  "add-company": "added", directory: "added from the employer directory", "edit-company": "edited", fill: "filled in its details", about: "wrote its description",
  "add-role": "added the role", "edit-role": "edited the role", status: "changed the status", note: "added a note",
  book: "booked a date", rebook: "moved a date", unbook: "dropped a date",
};
// bookkeeping; "logo" is the file name, logo_file the picture
const HIDDEN_FIELDS = new Set(["kept", "created", "logo", "id", "company", "co_app", "jd_read"]);

const blank = (v) => v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length);

function changeValue(k, v) {
  if (blank(v)) return t("(empty)");
  if (k === "logo_file") return t("a picture");
  if (k === "hq") return placeName(v);
  if (k === "places") return listOf(v.map(placeText));
  if (k === "aliases") return listOf(v);
  if (k === "sites") return v.map((s) => s.url).join("\n");
  if (k === "about") return v.summary || t("{n} points", { n: (v.points || []).length });
  if (k === "sources") return Object.entries(v).map(([f, u]) => `${t(CHANGE_FIELDS[f] || f)}: ${u}`).join("\n");
  if (k === "status") return huntState(v);
  if (k === "nature") return natureName(v);
  if (k === "industries") return listOf(v.map(industryName));
  if (k === "subset") return subsetName(subsets().find((x) => x.id === v)) || v;
  if (k === "platform") return platformName(v);
  if (k === "facts") {
    const points = Object.keys(POINT_NAMES).map((p) => [p, pointText(v, p)]).filter(([, text]) => text)
      .map(([p, text]) => `${t(POINT_NAMES[p])}: ${text}` + (v[p] && v[p].as_of ? ` (${t("as of {date}", { date: v[p].as_of })})` : ""));
    return [v.group && t("Figures of its group"), ...points].filter(Boolean).join("\n") || t("(empty)");
  }
  if (k === "channel") return t(HCHANNELS[v] || v);
  if (k === "batch") return t(BATCH_NAMES[v] || v);
  if (k === "sent") return v.map(sentText).join("\n");
  if (k === "schedule") return v.map((e) => [evTitle(e), e.at ? bookedWhen(e.at, { weekday: false }) : ""].filter(Boolean).join("  ")).join("\n");
  return typeof v === "string" || typeof v === "number" ? String(v) : JSON.stringify(v);
}

async function historyModal({ target = "", name = "" } = {}) {
  const root = $("#modal-root");
  const close = () => { root.replaceChildren(); document.removeEventListener("keydown", onKey, true); };
  const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  document.addEventListener("keydown", onKey, true);
  const list = h("div", { class: "hist-list" }, h("p", { class: "muted" }, t("Loading…")));
  root.replaceChildren(h("div", { class: "modal-back", onmousedown: besideDialog(() => close()) },
    h("div", { class: "modal hist-modal", role: "dialog", "aria-modal": "true", "aria-label": t("What the AI changed") },
      h("h3", null, name ? t("What the AI changed in {name}", { name }) : t("What the AI changed")),
      h("p", null, t("Every change a chat made to a company or a role. Undo puts back what that change replaced; a field you or another chat changed since stays as it is.")),
      list,
      h("div", { class: "acts" }, h("button", { class: "btn primary", id: "hist-close", onclick: close }, t("Done"))))));
  setTimeout(() => $("#hist-close")?.focus(), 0);
  let chats = {};
  try { chats = Object.fromEntries(((await api("GET", "/api/chats")).chats || []).map((c) => [c.id, c.title])); } catch { /* titles are a nicety */ }
  const paint = async () => {
    let rows;
    try { rows = (await api("GET", "/api/hunt/history" + (target ? "?target=" + encodeURIComponent(target) : ""))).history; }
    catch (err) { list.replaceChildren(h("p", { class: "muted" }, err.message)); return; }
    if (!rows.length) { list.replaceChildren(h("p", { class: "muted hist-empty" }, t("No chat has changed anything here yet."))); return; }
    const opened = openFolds(list);   // an undo draws the list anew: the changes opened on other rows stay open
    list.replaceChildren(...rows.map((e) => {
      const keys = e.before === null ? [] : Object.keys(e.after).filter((k) => !HIDDEN_FIELDS.has(k));
      const when = e.at.slice(5, 16).replace("T", " ");
      const undo = e.undone
        ? h("span", { class: "muted hist-done" }, t("Undone {when}", { when: e.undone.slice(5, 16).replace("T", " ") }))
        : h("button", { class: "btn sm", "data-hid": e.id, onclick: async (ev) => {
          ev.currentTarget.disabled = true;
          try {
            const r = await api("POST", `/api/hunt/history/${encodeURIComponent(e.id)}/undo`);
            const back = r.restored.filter((k) => !HIDDEN_FIELDS.has(k)).map((k) => t(CHANGE_FIELDS[k] || k));
            const kept = r.kept.filter((k) => !HIDDEN_FIELDS.has(k)).map((k) => t(CHANGE_FIELDS[k] || k));
            toast(r.restored[0] === "*" ? t("Undone: {name} is gone again", { name: e.name })
              : kept.length ? t("Undone: {back} put back; {kept} changed since, so left as it is", { back: listOf(back) || "—", kept: listOf(kept) })
              : t("Undone: {back} put back", { back: listOf(back) }));
            await loadHunt({ quiet: true });
          } catch (err) { toast(err.message, { warn: true }); }
          paint();
        } }, icon("undo"), t("Undo"));
      return h("div", { class: "hist-row" + (e.undone ? " is-undone" : ""), "data-id": e.id },
        h("div", { class: "hist-main" },
          h("div", { class: "hist-what" }, h("b", null, e.name), h("span", { class: "hist-act" }, t(CHANGE_CMDS[e.cmd] || e.cmd))),
          h("div", { class: "muted hist-meta" }, when, chats[e.chat] ? h("span", { class: "hist-chat", title: chats[e.chat] }, chats[e.chat]) : null),
          keys.length > 0 && h("details", { class: "hist-diff", "data-fold": "hist:" + e.id },
            h("summary", null, icon("chevRight"), h("span", null, listOf(keys.map((k) => t(CHANGE_FIELDS[k] || k))))),
            keys.map((k) => h("div", { class: "hist-field" }, h("div", { class: "hist-k" }, t(CHANGE_FIELDS[k] || k)),
              h("div", { class: "hist-before" + (blank(e.before[k]) ? " is-blank" : "") }, changeValue(k, e.before[k])),
              h("div", { class: "hist-after" + (blank(e.after[k]) ? " is-blank" : "") }, changeValue(k, e.after[k])))))),
        undo);
    }));
    reopenFolds(list, opened);
  };
  paint();
}

// ---- the employer directory (公司库, jobhunt/directory.py): every employer of the open campus-employers database,
// read-only and apart from the user's own list, which only gets the ones they add (2026-11-20). The server pages and
// filters it (9,000 rows and more): the window holds one page at a time, and "Load more" adds the next.
const DIR = { q: "", country: "", industry: "", nature: "", careers: false, unadded: false, data: null, rows: [], error: "", shownFor: null, seq: 0, timer: null, asking: null, ahead: null, busy: new Set() };

function loadDirectory(how = {}) {
  if (how.again && !DIR.data && DIR.asking) return DIR.asking;   // its first page is on the way
  const p = DIR.asking = askDirectory(how).finally(() => { if (DIR.asking === p) DIR.asking = null; });
  return p;
}
// its first page is fetched while the companies are looked at: the server reads its 40,000 rows then, and the
// directory opens with them (2026-12-30: "Loading…" for two to three seconds on its first look)
function directoryAhead() {
  if (DIR.data || DIR.asking || DIR.ahead || H.tab !== "companies") return;
  DIR.ahead = setTimeout(() => { DIR.ahead = null; if (!DIR.data && W.ws === "fill") loadDirectory({ again: true }); }, 800);
}
async function askDirectory({ more = false, again = false } = {}) {
  const seq = ++DIR.seq;
  const keep = again ? Math.max(50, DIR.rows.length) : 50;   // read again: as many as are on the page, which stays where it is
  const q = new URLSearchParams({ q: DIR.q, country: DIR.country, industry: DIR.industry, nature: DIR.nature,
    careers: DIR.careers ? "1" : "", unadded: DIR.unadded ? "1" : "" });
  const asked = q.toString();
  try {
    const r = await api("GET", `/api/hunt/directory?${asked}&offset=${more ? DIR.rows.length : 0}&limit=${keep}`);
    if (seq !== DIR.seq) return;   // a newer search was sent meanwhile: its answer is the one shown
    DIR.data = r; DIR.error = ""; DIR.shownFor = asked;
    DIR.rows = more ? [...DIR.rows, ...r.rows] : r.rows;
  } catch (e) {
    if (seq !== DIR.seq) return;
    // the rows in hand answer other words or filters: the error takes their place, with a way to ask again
    if (asked !== DIR.shownFor) DIR.error = e.message;
    else toast(e.message, { warn: true });
  }
  if (H.page && H.page.kind === "directory") paintHunt();
}

function directorySet(fields, { now = true } = {}) {
  Object.assign(DIR, fields);
  clearTimeout(DIR.timer);
  if (now) loadDirectory();
  else DIR.timer = setTimeout(() => loadDirectory(), 160);   // typing: once the word is there
}

function directoryPage() {
  const d = DIR.data;
  const failed = () => h("div", { class: "dir-none", id: "dir-failed", role: "alert" }, h("div", { class: "t" }, t("The employer directory could not be loaded")),
    h("p", null, DIR.error), h("button", { class: "btn", id: "dir-retry", onclick: (e) => { e.currentTarget.disabled = true; loadDirectory(); } }, icon("refresh"), t("Try again")));
  if (!d && DIR.error) return [backTo("companies", t("Employer directory")), failed()];
  if (!d) { loadDirectory({ again: true }); return [backTo("companies", t("Employer directory")), h("div", { class: "muted" }, t("Loading…"))]; }
  const all = d.countries.reduce((n, c) => n + c.employers, 0);
  const search = clearable(h("input", { class: "hunt-search dir-search", type: "search", id: "dir-search", value: DIR.q, spellcheck: "false",
    placeholder: t("Search by name, industry or city"), "aria-label": t("Search by name, industry or city"),
    oninput: (e) => directorySet({ q: e.target.value }, { now: false }) }));
  const country = uiSelect({ id: "dir-country", label: t("Country or region"), value: DIR.country, cls: "dir-pick",
    options: [{ value: "", label: t("All countries and regions"), hint: num(all) },
      ...d.countries.map((c) => ({ value: c.code, label: c.name, hint: num(c.employers) }))],
    onChange: (v) => directorySet({ country: v }) });
  const industry = uiSelect({ id: "dir-industry", label: t("Industry"), value: DIR.industry, search: true, cls: "dir-pick",
    options: [{ value: "", label: t("All industries") }, ...d.industries.map(([id, n]) => ({ value: id, label: industryName(id), hint: num(n) })),
      ...(DIR.industry && !d.industries.some(([id]) => id === DIR.industry) ? [{ value: DIR.industry, label: industryName(DIR.industry), hint: "0" }] : [])],
    onChange: (v) => directorySet({ industry: v }) });
  const nats = Object.entries(d.natures).sort((a, b) => b[1] - a[1]);
  const nature = uiSelect({ id: "dir-nature", label: t("Nature"), value: DIR.nature, cls: "dir-pick",
    options: [{ value: "", label: t("All types") }, ...nats.map(([id, n]) => ({ value: id, label: id ? natureName(id) : t("Unclassified"), hint: num(n) }))],
    onChange: (v) => directorySet({ nature: v }) });
  const careers = h("button", { type: "button", class: "dir-toggle" + (DIR.careers ? " on" : ""), id: "dir-careers", "aria-pressed": String(DIR.careers),
    onclick: () => directorySet({ careers: !DIR.careers }) }, DIR.careers ? icon("check") : null, t("Careers site confirmed"));
  // the ones the user has already: counted among what the filters leave, and hidden on demand
  const unadded = h("button", { type: "button", class: "dir-toggle" + (DIR.unadded ? " on" : ""), id: "dir-unadded", "aria-pressed": String(DIR.unadded),
    onclick: () => directorySet({ unadded: !DIR.unadded }) }, DIR.unadded ? icon("check") : null, t("Not yet in your companies only"));
  const count = DIR.unadded
    ? t("{n} employer not yet in your companies", { n: d.total.toLocaleString() }, "{n} employers not yet in your companies")
    : d.added ? t("{n} employers, {m} of them in your companies", { n: d.total.toLocaleString(), m: d.added.toLocaleString() })
    : t("{n} employer", { n: d.total.toLocaleString() }, "{n} employers");
  const shown = DIR.rows;
  return [backTo("companies", t("Employer directory")), h("div", { class: "dir-page" },
    h("div", { class: "hunt-head" }, h("h1", null, t("Employer directory")),
      h("p", null, t("Employers that hire graduates, from the open campus-employers database: {n} in {k} countries and regions, updated {date}. Adding one puts it in your companies; the others stay here.",
        { n: all.toLocaleString(), k: d.countries.length, date: d.updated || "—" }))),
    h("div", { class: "hunt-tools dir-tools" }, search, country.el, industry.el, nature.el, careers, unadded,
      h("span", { class: "spacer" }), !DIR.error && h("span", { class: "dir-count", id: "dir-count" }, count)),
    DIR.error ? failed() : shown.length
      ? h("div", { class: "dir-list", id: "dir-list" },
        h("div", { class: "dir-row dir-head", "aria-hidden": "true" }, h("div", null, t("Company")),
          h("div", { class: "dir-facts" }, h("div", null, t("Industry")), h("div", null, t("Strength")),
            h("div", { class: "dir-place" }, h("div", null, t("Headquarters and cities")), h("div", null, t("Nature")), h("div", null, t("Careers site")))),
          h("div", null)),
        h("div", { role: "list" }, shown.map(directoryRow)))
      : h("div", { class: "dir-none", id: "dir-none" }, h("div", { class: "t" }, t("No matching employers")),
        h("p", null, t("Try other words or fewer filters. A company that is not in the directory can be added from your companies with Add a company."))),
    !DIR.error && shown.length < d.total && h("div", { class: "dir-more" },
      h("button", { class: "btn", id: "dir-more", onclick: (e) => { e.currentTarget.disabled = true; loadDirectory({ more: true }); } },
        t("Load more ({n} of {total} shown)", { n: shown.length.toLocaleString(), total: d.total.toLocaleString() }))))];
}

function directoryRow(r) {
  const other = [r.full_name && r.full_name !== r.name ? r.full_name : "", ...(r.aliases || [])].filter(Boolean);
  const where = [r.hq, ...(r.cities || []).filter((x) => x !== r.hq)].filter(Boolean);
  const busy = DIR.busy.has(r.id);
  const act = r.added
    ? h("button", { class: "btn sm ghost dir-added", "data-added": r.added.id, title: t("Open {company}", { company: r.added.name }),
      onclick: () => openHunt("company", r.added.id) }, icon("check"), t("In your companies"))
    : h("button", { class: "btn sm dir-add" + (busy ? " is-busy" : ""), disabled: busy, onclick: () => addFromDirectory(r) },
      busy ? h("span", { class: "spin" }) : icon("plus"), t("Add"));
  return h("div", { class: "dir-row" + (r.added ? " is-added" : ""), role: "listitem", "data-id": r.id },
    h("div", { class: "dir-name" }, companyLogo(r, "", true),
      h("div", { class: "dir-title" }, h("span", { class: "dir-n" }, r.name), other.length > 0 && h("span", { class: "dir-other", title: listOf(other) }, listOf(other))),
      r.intro && h("div", { class: "dir-intro" }, r.intro),
      r.notes && h("div", { class: "dir-notes" }, icon("alert"), h("span", null, r.notes))),
    // columns under their heads; the last three (.dir-place) share one column when the window is narrower
    h("div", { class: "dir-facts" },
      h("div", { class: "dir-cell dir-ind" }, (r.industries || []).length ? industryChips(r.industries) : h("span", null, r.industry || "—"),
        (r.business || r.sub) && h("span", { class: "dir-sub" }, r.business || r.sub)),
      h("div", { class: "dir-cell dir-str" }, strengthCell(r.facts, 4) || h("span", { class: "dir-sub" }, "—")),
      h("div", { class: "dir-place" },
        h("div", { class: "dir-cell dir-where", title: listOf(where) }, where.length ? listOf(where) : "—"),
        h("div", { class: "dir-cell dir-nat" }, r.nature ? natureName(r.nature) : t("Unclassified")),
        h("div", { class: "dir-cell dir-site" }, r.campus_site
          ? h("a", { href: r.campus_site, "data-ext": "", title: r.campus_site }, r.system ? t("Careers site ({system})", { system: systemSaid(r.system) }) : t("Careers site"))
          : r.website ? h("a", { href: r.website, "data-ext": "", class: "dir-home", title: r.website }, t("Homepage")) : h("span", { class: "dir-sub" }, "—")))),
    h("div", { class: "dir-act" }, act));
}

async function addFromDirectory(r, { different = false } = {}) {
  DIR.busy.add(r.id);
  paintHunt();
  try {
    const got = await api("POST", "/api/hunt/directory/add", { id: r.id, different });
    r.added = got.company;
    toast(t("{company} was added to your companies", { company: got.company.name }),
      { action: { label: t("Open"), fn: () => openHunt("company", got.company.id) } });
    // the directory brings its introduction, industries, figures and logo; the rest (how it is doing, how it hires
    // graduates, an unlisted company's size and funding, its roles) the AI finds out
    // at once, as for a company added by hand (2026-12-22: companies added from here stayed half empty)
    askFill([got.company], { adding: true });
    loadHunt({ quiet: true });
  } catch (e) {
    if (e.status === 409 && e.data && e.data.same) r.added = { id: e.data.same.id, name: e.data.same.name };
    else if (e.status === 409 && e.data && (e.data.close || []).length) {
      DIR.busy.delete(r.id);
      paintHunt();
      const pick = await sameCompanyModal(r, e.data.close);
      if (pick === "different") addFromDirectory(r, { different: true });
      else if (pick) markSameCompany(r, pick);
      return;
    } else toast(e.message, { warn: true });
  }
  DIR.busy.delete(r.id);
  paintHunt();
}

// a directory row whose name is close to companies on the list: one of them (its names join that company, so the
// row shows as on the list from now on), or another company. Resolves to a company, "different", or null.
function sameCompanyModal(r, close) {
  return new Promise((resolve) => {
    const root = $("#modal-root");
    const end = (v) => { root.replaceChildren(); document.removeEventListener("keydown", onKey, true); resolve(v); };
    const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); end(null); } };
    const rows = close.map((c) => {
      const meta = [...(c.aliases || []).slice(0, 3), c.created ? t("added {date}", { date: c.created.slice(0, 10) }) : ""].filter(Boolean);
      return h("button", { type: "button", class: "same-pick", role: "listitem", "data-company": c.id, onclick: () => end(c) },
        h("span", { class: "same-text" }, h("span", { class: "same-name" }, c.name), meta.length > 0 && h("span", { class: "same-meta" }, listOf(meta))),
        h("span", { class: "same-go" }, t("This company")));
    });
    const other = h("button", { class: "btn primary", onclick: () => end("different") }, t("Add as another company"));
    document.addEventListener("keydown", onKey, true);
    root.replaceChildren(h("div", { class: "modal-back", onmousedown: besideDialog(() => end(null)) },
      h("div", { class: "modal same-modal", role: "dialog", "aria-modal": "true" },
        h("h3", null, t("Is “{name}” already in your companies?", { name: r.name })),
        h("p", null, t("Your companies have a similar name. If one of them is this employer, choose it: it is then shown as added here. Otherwise, add it as another company.")),
        h("div", { class: "same-list", role: "list" }, rows),
        h("div", { class: "acts" }, h("button", { class: "btn", onclick: () => end(null) }, t("Cancel")), other))));
    setTimeout(() => (root.querySelector(".same-pick") || other).focus(), 0);
  });
}

async function markSameCompany(r, c) {
  DIR.busy.add(r.id);
  paintHunt();
  try {
    const got = await api("POST", "/api/hunt/directory/same", { id: r.id, company: c.id });
    r.added = got.company;
    toast(t("{name} is now shown as {company} in your companies", { name: r.name, company: got.company.name }));
    loadHunt({ quiet: true });
    loadDirectory({ again: true });
  } catch (e) { toast(e.message, { warn: true }); }
  DIR.busy.delete(r.id);
  paintHunt();
}

function linkButton() {
  return h("button", { class: "btn sm", id: "hunt-from-link", disabled: !ui.chat.available,
    title: ui.chat.available ? t("Paste a posting's link: the AI reads it and fills in the company and the role") : missingAgentText(),
    onclick: addFromLink }, icon("link"), t("Add from a link"));
}

async function addFromLink() {
  const f = await formModal({ title: t("Add from a link"), ok: t("Read it"),
    message: t("The link to a posting. The AI reads it, adds its company (and finds out about it, when it is new) and the role, with its deadline."),
    fields: [{ key: "url", label: t("Link"), required: true, placeholder: "https://careers.example.com/campus/job/12345" }] });
  if (!f) return;
  let url = f.url.trim();
  if (!/^https?:\/\//i.test(url)) url = "https://" + url;
  // a link is one posting: a role on the list, or one a scan found (it becomes a role to apply to, no AI needed)
  let known;
  try { known = await api("POST", "/api/hunt/link", { url }); } catch (e) { toast(e.message); return; }
  if (known.found) {
    toast(known.found === "app" ? t("That posting is already on the list")
      : t("The scan had found {role}: it is on the list now, as Want to apply", { role: known.application.role }));
    await loadHunt({ quiet: true });
    openHunt("app", known.application.id);
    return;
  }
  const same = (u) => siteName(u).toLowerCase() === siteName(url).toLowerCase();
  const check = huntCheck((d) => {
    const a = d.applications.find((x) => same(x.url));
    if (a) return { ok: true, say: t("Added: {role} at {company}", { role: a.role, company: (d.companies.find((c) => c.id === a.company) || {}).name || "" }) };
    return { ok: false, say: t("No role with this link was added"),
      again: t("No role with the link {url} is on the list yet. Add it with add-role, or tell me why it can't be added.", { url }) };
  });
  aiRun("add-link", () => sendChat(t("Read this posting and add it: {url}", { url }), { fresh: true, title: t("Add a posting from {site}", { site: siteName(url).split("/")[0] }) }), check);
}

async function newApplication(companyId = null) {
  const cs = (H.data && H.data.companies) || [];
  const fixed = companyId ? huntCompany(companyId) : null;
  const v = await formModal({ title: t("Add an application"), ok: t("Add"), fields: [
    ...(fixed ? [] : [{ key: "company", label: t("Company"), required: true, list: cs.map((c) => c.name), placeholder: t("e.g. 星河科技") }]),
    { key: "role", label: t("Role"), required: true, placeholder: t("e.g. 服务端研发工程师") },
    { key: "url", label: t("Link"), hint: t("optional"), placeholder: "https://…" }],
    onOk: async (f, m) => {
      try {
        let cid = fixed ? fixed.id : f.cid || (cs.find((c) => c.name.toLowerCase() === f.company.toLowerCase()) || {}).id;
        if (!cid) {
          try { const made = (await api("POST", "/api/hunt/companies", { name: f.company, different: !!f.different })).company; cid = made.id; askFill([made], { adding: true }); }
          catch (e) {
            if (e.status === 409 && e.data && e.data.same) cid = e.data.same.id;   // one of its other names: that company
            else if (sameCompany(e, f.company, m, { label: (c) => t("Use {company}", { company: c.name }), pick: (c) => m.retry({ cid: c.id }) })) return;
            else throw e;
          }
        }
        m.close(await api("POST", `/api/hunt/companies/${encodeURIComponent(cid)}/roles`, { role: f.role, url: f.url }));
      } catch (e) { toast(e.message); }
    } });
  if (!v) return;
  await loadHunt({ quiet: true });
  if (!companyId) openHunt("app", v.application.id);
}

// ================================================================ a company's page
async function editCompany(id, fields, { repaint = true, failed = null } = {}) {
  try {
    const v = await api("PUT", `/api/hunt/companies/${encodeURIComponent(id)}`, fields);
    if (H.page && H.page.id === id) H.view = v;   // the user may be on another page by now
    if (H.data) H.data.companies = H.data.companies.map((c) => (c.id === id ? { ...c, ...v.company } : c));
    if (repaint) paintHunt();
    return true;
  } catch (e) { (failed || toast)(e.message); if (repaint) paintHunt(); return false; }
}

// a text field on a page: saved when it changes, without repainting (the caret stays). `save` says false when it was
// refused: the field then keeps what was typed, says it is not saved, and saves it again when it is next left.
const HF_UNSAVED = new Map();   // page and field -> what was typed, so a repaint doesn't lose it either
const HF_SHOWN = new Map();     // page and field -> the field on screen now: a save answered after a repaint is told to it
function hfield(label, value, save, { placeholder = "", hint = "", multiline = false, rows = 2, type = "text", id = null, link = false, on = pageKey() } = {}) {
  const key = on + "|" + label, unsaved = h("span", { class: "hint hf-unsaved", role: "status" });
  let busy = 0;
  const mark = () => {
    const bad = HF_UNSAVED.has(key);
    unsaved.textContent = bad ? t("Not saved") : "";
    input.classList.toggle("unsaved", bad);
    input.setAttribute("aria-invalid", String(bad));
  };
  const keepText = async (v) => {
    const was = value;
    value = v; busy++;
    const ok = (await save(v)) !== false;
    busy--;
    if (value !== v) return;   // changed again meanwhile: that save says how it stands
    if (ok) HF_UNSAVED.delete(key); else { value = was; HF_UNSAVED.set(key, v); }
    const shown = HF_SHOWN.get(key);
    if (shown && shown !== self) shown.saved(ok ? v : was);
    mark();
  };
  const self = { saved: (v) => { value = v; mark(); } };
  HF_SHOWN.set(key, self);
  const now = HF_UNSAVED.get(key) ?? (value || "");
  const attrs = { value: now, placeholder, spellcheck: "false", id, "aria-label": label,
    onchange: (e) => { const v = e.target.value.trim(); if (v !== (value || "")) keepText(v); else { HF_UNSAVED.delete(key); mark(); } },
    onblur: (e) => { if (!busy && HF_UNSAVED.has(key)) keepText(e.target.value.trim()); } };
  // rows 1: one value that wraps when long; Enter keeps it, like an input, rather than starting a second line
  const keep = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); e.target.blur(); } };
  const input = multiline ? h("textarea", { ...attrs, rows, ...(rows === 1 ? { class: "one-value", onkeydown: keep } : {}) }, now)
    : h("input", { ...attrs, type });
  mark();
  return h("div", { class: "field" }, h("label", null, label, hint && h("span", { class: "hint" }, hint), unsaved), link ? linkOpen(input) : input);
}

// a page's breadcrumb: the list it belongs to (named as its tab is), the pages between, then this page's name. It
// stays at the top while the page scrolls (2026-12-17) and starts on the page's own left edge, as its title does.
// Each item is a {label, go} to go back to, or this page's name (a string).
function crumbBar(cls, items, ...after) {
  const parts = [];
  items.filter(Boolean).forEach((x, i) => {
    if (i) parts.push(h("span", { class: "crumb-sep", "aria-hidden": "true" }, icon("chevRight")));
    parts.push(typeof x === "string" ? h("span", { class: "crumb-now", "aria-current": "page" }, x)
      : h("button", { type: "button", class: "crumb" + (i ? "" : " hunt-back"), onclick: x.go }, x.label));
  });
  return h("nav", { class: "crumbs " + cls, "aria-label": t("Breadcrumb") }, ...parts, ...(after.length ? [h("span", { class: "spacer" }), ...after] : []));
}
function backTo(tab, ...items) {
  return crumbBar("hunt-backbar", [{ label: t(HUNT_TABS[tab]), go: () => setHuntTab(tab) }, ...items]);
}
// a company's 网申 profile: under the company it belongs to
function backToCompany(cid, here) {
  const c = huntCompany(cid);
  return crumbBar("hunt-backbar", [{ label: t(HUNT_TABS.companies), go: () => setHuntTab("companies") },
    c && { label: c.name, go: () => openHunt("company", cid) }, here]);
}

async function openOnSite(url) {
  if (!/^https?:\/\//.test(url || "")) return;
  try {
    await api("POST", "/api/browser/do", { cmd: "open", url });
    await api("POST", "/api/browser/do", { cmd: "front" });
  } catch (e) { toast(e.message, { ms: 7000 }); }
}

function companyPage(v) {
  const c = v.company;
  const apps = v.applications;
  const save = (key) => (val) => editCompany(c.id, { [key]: val }, { repaint: false }).then((ok) => {
    if (ok && key === "name") { const hd = $(".hunt-wrap .ed-head h1"); if (hd) hd.textContent = val; }
    return ok;
  });
  const choices = subsets().filter((x) => x.id !== ALL);
  const pick = uiSelect({ id: "company-subset", label: t("Subset"), value: c.subset || null, placeholder: t("Pick a subset"),
    options: choices.map((x) => ({ value: x.id, label: subsetName(x), hint: (versionStatus(x.id) || {}).last_sent ? "v" + vName(x.id, versionStatus(x.id).last_sent) : "" })),
    onChange: (val) => editCompany(c.id, { subset: val }) });
  const st = c.subset ? versionStatus(c.subset) : null;
  const siteApps = apps.filter((a) => a.channel === "site");
  const unsent = siteApps.filter((a) => !(a.sent || []).length);
  const add = h("input", { class: "su-add-input", id: "company-add-role", "data-draft": "role:" + c.id, placeholder: t("Add a role and press Enter (several at once: separate them with commas)"), spellcheck: "false",
    onkeydown: (e) => {
      if (e.key !== "Enter" || e.isComposing) return;
      const names = e.target.value.split(/[\n,，;；]/).map((x) => x.trim()).filter(Boolean);
      if (!names.length) return;
      e.target.value = "";   // taken: the next ones can be typed at once, and are added after these
      ROLES_ADDING = ROLES_ADDING.then(async () => {
        const refused = [];
        for (const role of names) {
          try { await api("POST", `/api/hunt/companies/${encodeURIComponent(c.id)}/roles`, { role }); }
          catch (err) { toast(err.message); refused.push(role); }
        }
        await loadHunt({ quiet: true });
        giveBack("role:" + c.id, refused);
      });
    } });
  const roles = apps.map((a, i) => h("div", { class: "su-role", "data-id": a.id },
    h("span", { class: "su-n" }, a.channel === "site" ? a.order : "·"),
    h("button", { class: "su-main linkish", onclick: () => openHunt("app", a.id) },
      h("span", { class: "su-name" }, a.role), h("span", { class: "su-url" }, channelText(a), a.sent && a.sent.length ? " · " + sentText(a.sent[a.sent.length - 1]) : "")),
    hChip(a.status),
    h("span", { class: "su-acts" },
      h("button", { class: "btn icon sm ghost", title: t("Move up"), "aria-label": t("Move up"), disabled: i === 0, onclick: () => moveApp(a, -1) }, icon("up")),
      h("button", { class: "btn icon sm ghost", title: t("Move down"), "aria-label": t("Move down"), disabled: i === apps.length - 1, onclick: () => moveApp(a, 1) }, icon("down")))));
  const ab = c.about;
  return [
    backTo("companies", c.name),
    h("div", { class: "ed-head" }, companyLogo(c, "lg"), h("h1", null, c.name), h("span", { class: "id" }, c.id), h("span", { class: "ed-acts" },
      h("button", { class: "btn sm", id: "company-fill", "data-ai": aiKey("fill", [c]), title: ui.chat.available ? null : missingAgentText(), disabled: !ui.chat.available, onclick: () => askFill([c]) }, icon("sparkle"),
        filledSome(c) ? t("Ask AI to fill it in again") : t("Ask AI to fill it in")),
      c.site && h("button", { class: "btn sm", title: c.site, onclick: () => openInBrowser(c.site) }, icon("external"), t("Open its site")),
      h("button", { class: "btn icon ghost", title: t("More"), "aria-label": t("More"), onclick: (e) => openMenu(e.currentTarget, [
        c.site && { label: t("Open it in Resume Studio's browser"), icon: "globe", onClick: () => openOnSite(c.site) },
        { label: t("What the AI changed"), icon: "history", onClick: () => historyModal({ target: c.id, name: c.name }) },
        c.site && { label: t("Sign in to it in Resume Studio's browser"), icon: "user", onClick: () => signInMode(c.site) },
        companySite(c.id) && { label: t("Stop keeping a copy of your profile there"), icon: "x", onClick: () => removeCompanySite(c) },
        { label: c.logo ? t("Change the logo…") : t("Add a logo…"), icon: "file", onClick: () => pickLogo(c) },
        c.logo && { label: t("Remove the logo"), icon: "x", onClick: () => removeLogo(c) },
        (c.kept || []).length > 0 && { label: t("Let AI fill the fields you edited too"), icon: "sparkle", onClick: () => editCompany(c.id, { kept: [] }) },
        "sep",
        { label: t("Delete this company"), icon: "trash", danger: true, onClick: () => deleteCompany(c, apps.length) }], { align: "end" }) }, icon("more")))),
    card(t("Roles"), siteApps.length ? t("on its own site, in your order of preference") : t("the roles you apply for here"), [
      roles.length ? h("div", { class: "su-roles" }, roles) : h("p", { class: "muted card-p" }, t("No roles yet: add the ones you apply for below.")),
      add,
    ], { fold: "company-roles" }),
    postingsCard(v),
    companyFactsCard(c),
    card(t("Its careers site"), t("one profile there, filled from a subset"), [
      h("div", { class: "field" }, h("label", null, t("Its careers sites"), h("span", { class: "hint" }, keptHint(c, "sites") || t("scanned for open roles"))), sitesEditor(c, (v.scan || {}).sites || {}, (v.scan || {}).tried || {}, (v.scan || {}).missed || {})),
      h("div", { class: "grid2" }, hfield(t("Where you sign up"), c.site, save("site"), { placeholder: "https://careers.example.com/campus", hint: keptHint(c, "site"), link: true }),
        hfield(t("Account"), c.account, save("account"), { placeholder: t("e.g. the phone or email you signed up with"), hint: t("never a password") })),
      h("div", { class: "field" }, h("label", null, t("Filled from"), h("span", { class: "hint" }, t("the subset this site gets"))), h("div", { class: "su-subset" }, pick.el,
        st && h("span", { class: "chip" }, !st.last_sent ? t("Not sent yet") : st.sent_same ? `v${vName(c.subset, st.sent_same)}` : t("v{n} · not sent yet", { n: st.next })),
        c.subset && c.subset_exists && h("button", { class: "btn sm ghost", onclick: () => previewSubset(c.subset) }, icon("file"), t("Preview")))),
      c.subset && !c.subset_exists && h("p", { class: "muted card-p" }, t("This subset is gone; pick another.")),
      companyProfileField(c),
      h("p", { class: "card-p muted" }, t("When you submit the sign-up on the site, mark it here: the subset is kept as a version (if it changed) and pinned on every role there that hasn't gone out yet.")),
      h("div", { class: "row" }, h("button", { class: "btn primary", id: "company-send", disabled: !(c.subset && c.subset_exists && unsent.length), onclick: () => sendCompany(c, unsent) },
        icon("check"), unsent.length ? t("Mark as sent ({n})", { n: unsent.length }) : t("Mark as sent")),
        siteApps.length > 0 && !unsent.length ? h("span", { class: "muted" }, t("Every role here has gone out."))
          : !siteApps.length ? h("span", { class: "muted" }, t("First add the roles you apply for on its site, under Roles."))
          : !(c.subset && c.subset_exists) && h("span", { class: "muted" }, t("First pick the subset this site gets, above."))),
    ], { fold: "company-site" }),
    card(t("About {company}", { company: c.name }), ab && ab.read_at ? t("read {date}", { date: ab.read_at }) : t("not looked into yet"), [
      languageBar(c),
      ab && ab.summary ? h("p", { class: "about-summary" }, ab.summary) : h("p", { class: "muted card-p" }, t("The AI can find out what it does, how it is doing, its prospects and how it hires graduates, with a source for every point.")),
      ab && (ab.points || []).length > 0 && h("div", { class: "about-points" }, ab.points.map((p) => h("div", { class: "about-point" },
        p.topic && h("b", null, p.topic), h("span", null, p.text),
        (p.sources || []).length > 0 && h("span", { class: "about-src" }, p.sources.map((s, k) => h("a", { href: s, "data-ext": "", title: s }, `[${k + 1}]`)))))),
    ], { fold: "company-about" }),
    strengthCard(c),
    card(t("Company details"), t("filled by AI, each with its source; what you edit stays yours"), [
      h("div", { class: "grid2" }, hfield(t("Name"), c.name, save("name")), hfield(t("Also called"), (c.aliases || []).join(", "), save("aliases"), { placeholder: "Xinghe, Nebula", hint: keptHint(c, "aliases") || t("The AI knows it by these too") })),
      hfield(t("Homepage"), c.homepage, save("homepage"), { placeholder: "https://www.example.com", link: true, id: "company-homepage" }),
      // short fields pair up; a field whose height varies (a place picker, a sentence the AI wrote) has a row of its
      // own and wraps: side by side, the taller one pushed its neighbour down and cut long text off (2026-11-11)
      industriesField(c),
      hfield(t("Business"), c.industry, save("industry"), { hint: keptHint(c, "industry"), multiline: true, rows: 1, placeholder: t("its products, services or fields") }),
      h("div", { class: "field", id: "company-nature" }, h("label", null, t("Nature"),
        h("span", { class: "hint" }, keptHint(c, "nature") || t("tracks for some kinds of company only go by it"))),
        uiSelect({ id: "company-nature-pick", label: t("Nature"), value: c.nature || "", cls: "co-nature-pick",
          options: [{ value: "", label: t("Not filled in") }, ...companyNatureOptions(c)],
          onChange: (v) => { c.nature = v; save("nature")(v); } }).el,
        c.short_of && h("p", { class: "co-short", id: "company-short-of" }, icon("alert"), h("span", null, shortOfText(c),
          " ", h("button", { class: "linkish", onclick: () => openProfileWork() }, t("Your status is in your profile"))))),
      h("div", { class: "field", id: "company-hq" }, h("label", null, t("Headquarters"), keptHint(c, "hq") && h("span", { class: "hint" }, keptHint(c, "hq"))),
        placesEditor(c.hq ? [c.hq] : [], (v) => { c.hq = v[0] || null; save("hq")(v[0] || ""); }, { single: true, draft: "hq:" + c.id })),
      h("div", { class: "field", id: "company-places" }, h("label", null, t("Hires in"), h("span", { class: "hint" }, keptHint(c, "places") || t("the cities it hires in: they put it on the map"))),
        placesEditor(c.places, (v) => { c.places = v; save("places")(v); }, { draft: "places:" + c.id })),
      hfield(t("Notes"), c.note, save("note"), { multiline: true, placeholder: t("e.g. which batch (提前批 / 正式批), what you heard") }),
    ], { fold: "company-details" }),
    card(t("What happened"), v.events.length ? t("{n} event", { n: v.events.length }, "{n} events") : "", [timeline(v.events, apps)], { fold: "company-history" }),
  ];
}

// the user's online resume on the company's careers site (its 网申 profile), kept like a platform's: a local copy,
// read by a recorded route, filled from the subset above with ticked changes (docs/JOB_HUNT.md step 4)
function companyProfileField(c) {
  if (!F.sites) { loadFill(); return null; }
  const s = companySite(c.id);
  const label = h("label", null, t("Application profile"), h("span", { class: "hint" }, t("your online resume on its careers site")));
  if (!s) {
    return h("div", { class: "field", id: "company-profile" }, label,
      h("div", { class: "co-profile" },
        h("span", { class: "muted" }, c.site ? t("Resume Studio can keep a copy of it, field by field, and fill it from the subset above, as for LinkedIn.")
          : t("First give the address where you sign up, above.")),
        h("button", { class: "btn sm", id: "company-profile-add", disabled: !c.site, onclick: () => addCompanySite(c) }, icon("plus"), t("Keep a copy of it"))));
  }
  const state = s.check_error ? h("span", { class: "fs-status bad" }, icon("alert"), t("The last check didn't finish."))
    : s.signed_out ? h("span", { class: "state-chip s-warn" }, t("Sign in"))
    : h("span", { class: "c-muted" }, !s.synced_at ? t("Not read yet") : s.conflicts ? t("{n} conflict", { n: s.conflicts }, "{n} conflicts")
      : s.changes ? t("{n} change to push", { n: s.changes }, "{n} changes to push") : t("In step"));
  return h("div", { class: "field", id: "company-profile" }, label,
    h("div", { class: "co-profile" }, state,
      h("span", { class: "spacer" }),
      h("button", { class: "btn sm", id: "company-profile-open", onclick: () => openHunt("platform", s.id) }, icon("file"), t("Open the copy"))));
}

async function addCompanySite(c, { tab = null } = {}) {
  let r;
  try { r = await api("POST", "/api/autofill/sites", { company: c.id }); }
  catch (e) { toast(e.message, { ms: 7000 }); return; }
  F.sites = r.sites; F.presets = r.presets;
  await openHunt("platform", r.site.id, { tab });
}

async function removeCompanySite(c) {
  const s = companySite(c.id);
  if (!s) return;
  const ok = await modal({ title: t("Stop keeping a copy of your profile on {company}'s site?", { company: c.name }),
    message: t("Nothing changes on the site itself. What the AI read there stays saved: keep a copy again to get it back."), ok: t("Stop"), danger: true });
  if (!ok) return;
  F.gone = s.id;   // its "changed" event may come before this answer: nothing asks for the removed site meanwhile
  try { const r = await api("DELETE", "/api/autofill/" + encodeURIComponent(s.id)); F.sites = r.sites; F.presets = r.presets; }
  catch (e) { toast(e.message); return; }
  finally { F.gone = null; }
  delete F.view[s.id];
  // the site last open was this one (opened from the company table): the next site page opens a platform instead
  if (F.site === s.id && platformSites().length) { F.site = platformSites()[0].id; store("fill-site", F.site); }
  paintFill();
}

// on a careers site's row: whether a scan reads it by itself (Scanner.site_status), said on every row, and how:
// code built into the app for its recruiting system, or a route the AI recorded once (2026-11-12)
function siteScanChip(how, list, tried = "") {
  const [cls, say, why] = how === "api" ? ["ok", t("Scanned automatically (built in)"), list
      ? t("Its list is at {list}, read through its recruiting system's public API, no AI", { list: siteName(list) })
      : t("Read through its recruiting system's public API, no AI")]
    : how === "route" ? ["ok", t("Scanned automatically (AI-recorded)"), t("Read the way the AI recorded once, no AI")]
    : how === "none" ? ["", t("No job list (verified by the AI)"), t("The AI showed this site lists no roles; the evidence is below the site")]
    : how === "no" && tried ? ["warn", t("The AI tried; still can't be scanned"), [t("The AI tried to learn it {when}, and the scan still can't read it", { when: huntWhen(tried) }),
      list && t("Its list is at {list}, but no scan reads that address yet", { list: siteName(list) })].filter(Boolean).join(t("; "))]
    : how === "no" ? ["warn", t("Can't be scanned automatically yet"), list ? t("Its list is at {list}, but no scan reads that address yet", { list: siteName(list) })
      : t("The AI has to read it once and record how")]
    : ["", t("Not checked yet"), t("The next scan finds out whether it can read this site by itself")];
  return h("span", { class: "site-scan " + cls, title: why }, icon(cls === "ok" ? "check" : cls === "warn" ? "alert" : how === "none" ? "minus" : "history"), say);
}

// one Enter's roles after another's: their order is the order of preference
let ROLES_ADDING = Promise.resolve();
// what the server refused goes back into the box it was typed in, before what was typed there since
function giveBack(draft, refused) {
  const box = refused.length && [...document.querySelectorAll("[data-draft]")].find((x) => x.dataset.draft === draft);
  if (box) box.value = [...refused, box.value].filter(Boolean).join(", ");
}

const SITE_KINDS = { campus: "Campus", intern: "Internships", social: "Experienced", other: "Other" };

// under a site's row: who runs it when it is under another domain than the company's (a name that differs reads as
// another company's: 连尚网络's roles on cn.wifi.com, 2026-11-24), and the AI's evidence that it lists no roles,
// which the user can take back (the site is then learned again)
function siteNotes(c, x, unmark) {
  const notes = [];
  if (x.owner) notes.push(h("div", { class: "co-site-whose muted" }, icon("link"), h("span", null, t("Operator: {owner}", { owner: x.owner })),
    x.owner_source && h("a", { href: x.owner_source, "data-ext": "", class: "src-link", title: x.owner_source }, t("source: {site}", { site: siteName(x.owner_source) }))));
  else if ((c.owner_missing || []).includes(x.url)) notes.push(h("div", { class: "co-site-whose warn" }, icon("alert"),
    h("span", null, t("This site is under another domain than the company's, and its relation to the company has not been stated."))));
  if (x.no_list) notes.push(h("details", { class: "co-site-proof", "data-fold": "proof:" + x.url },
    h("summary", null, icon("chevRight"), h("span", null, t("On {date}, the AI verified that this site provides no job list. View the evidence", { date: x.no_list.at }))),
    h("div", { class: "co-site-proof-body" }, x.no_list.evidence,
      h("button", { class: "btn sm", onclick: unmark }, t("Withdraw this finding")))));
  return notes.length ? h("div", { class: "co-site-notes" }, notes) : null;
}

// the company's careers sites, each one changeable: its kind, its address (emptied, it goes), or gone; and more
function sitesEditor(c, scans = {}, tried = {}, missed = {}) {
  const sites = (c.sites || []).map((x) => ({ ...x }));
  const save = () => editCompany(c.id, { sites });
  const kinds = Object.entries(SITE_KINDS).map(([value, label]) => ({ value, label: t(label) }));
  const rows = sites.map((x, i) => [h("div", { class: "co-site co-site-edit" },
    uiSelect({ label: t("Kind"), value: x.kind || null, cls: "sm", options: kinds, placeholder: t("Kind not set"),
      onChange: (v) => { x.kind = v; save(); } }).el,
    h("input", { class: "co-site-input", value: x.url, spellcheck: "false", "aria-label": t("Address"),
      onchange: (e) => { const v = e.target.value.trim(); if (v === x.url) return; if (v) x.url = v; else sites.splice(i, 1); save(); } }),
    x.system && h("span", { class: "muted" }, systemSaid(x.system)),
    siteScanChip(scans[x.url], x.list, tried[x.url]),
    // readable, but the last scan read nothing or only some pages of it: said beside the tick, never hidden by it
    missed[x.url] && h("span", { class: "site-scan warn site-missed", title: missed[x.url] === "refused"
      ? t("The site refused the scan's request; some sites accept visitors from mainland China only. The next scan asks again")
      : missed[x.url] === "unreached"
      ? t("It didn't answer when asked which recruiting system it runs on; the next scan asks again")
      : t("The last scan's red bar says which page and why") },
      icon("alert"), missed[x.url] === "refused" ? t("Access refused this time")
        : missed[x.url] === "unreached" ? t("Didn't connect this time")
        : missed[x.url] === "none" ? t("Nothing read this time") : t("Not all read this time")),
    h("button", { class: "btn icon sm ghost", title: t("Open it in your everyday browser"), "aria-label": t("Open it in your everyday browser"), onclick: () => openInBrowser(x.url) }, icon("external")),
    h("button", { class: "btn icon sm ghost", title: t("Remove this site"), "aria-label": t("Remove this site"), onclick: () => { sites.splice(i, 1); save(); } }, icon("x"))),
    // taken back through the same command the AI records it with: the site is at once one to learn again
    siteNotes(c, x, () => api("POST", "/api/hunt/do", { cmd: "no-list", args: { ref: c.id, url: x.url, evidence: "" } }).catch((e) => toast(e.message)))]);
  const add = h("input", { class: "su-add-input", id: "company-add-site", "data-draft": "site:" + c.id, spellcheck: "false", placeholder: t("Add a careers site: paste its address and press Enter"),
    onkeydown: (e) => {
      if (e.key !== "Enter" || e.isComposing) return;
      const url = e.target.value.trim();
      if (!url) return;
      // no kind until someone has looked at the site: the user, or the AI when it learns the site
      sites.push({ url, kind: "", system: "" });
      e.target.value = "";
      save().then((ok) => { if (!ok) giveBack("site:" + c.id, [url]); });
    } });
  return h("div", { class: "co-sites" }, rows, add);
}
const filledSome = (c) => !!(c.industry || c.strength || Object.keys(c.facts || {}).length || c.logo || (c.about && c.about.summary));

// next to a field's label: where Claude found it, or that it is the user's now
function keptHint(c, key) {
  if ((c.kept || []).includes(key)) return t("yours: the AI leaves it");
  const src = (c.sources || {})[key];
  if (!src) return "";
  let host = src;
  try { host = new URL(src).hostname.replace(/^www\./, ""); } catch (e) { /* keep it as written */ }
  return h("a", { href: src, "data-ext": "", class: "src-link", title: src }, t("source: {site}", { site: host }));
}

// the logo is the user's to change: a picture they pick, or none (a wrong one); either way Claude leaves it
async function pickLogo(c) {
  try {
    const r = await api("POST", "/api/pick", { kind: "files" });
    const path = (r.paths || [])[0];
    if (!path) return;
    H.view = await api("PUT", `/api/hunt/logos/${encodeURIComponent(c.id)}`, { path });
    paintHunt();
    loadHunt({ quiet: true });
  } catch (e) { toast(e.message); }
}

async function removeLogo(c) {
  try {
    H.view = await api("DELETE", `/api/hunt/logos/${encodeURIComponent(c.id)}`);
    paintHunt();
    loadHunt({ quiet: true });
  } catch (e) { toast(e.message); }
}

// what Claude writes about a company (industry, strength, size, the About) is in the language of where the user
// goes for it, among their resume's languages: not the window's, which they switch (jobhunt/writing.py, 2026-10-27)
function researchWhy(r) {
  const place = r.place ? placeName({ id: r.place, area: r.place_name }) : "";
  return r.why === "applying" ? t("you apply in {place}", { place }) : r.why === "hq" ? t("its headquarters is in {place}", { place })
    : r.why === "fallback" ? t("{place} speaks none of your resume's languages", { place }) : "";
}
const wrongLanguage = (c) => !!(c.research && c.research.rewrite);
function askRewrite(cs) {
  if (!ui.chat.available || !cs.length) return;
  const ids = cs.map((c) => c.id);
  const check = huntCheck((d) => {
    const left = huntOf(d, ids).filter(wrongLanguage);
    if (!left.length) return { ok: true, say: t("Rewritten, each in its own language: {names}", { names: listOf(huntOf(d, ids).map((c) => c.name)) }) };
    const names = listOf(left.map((c) => c.name));
    return { ok: false, say: t("Still in another language than theirs: {names}", { names }),
      again: t("These are still described in another language than theirs: {names}. Write each again in its language, with the same facts and sources.", { names }) };
  });
  aiRun(aiKey("rewrite", cs), () => sendChat(cs.length === 1
    ? t("Write what is known about {company} again in {lang}: its business and the About, with the same facts and sources.", { company: cs[0].name, lang: cs[0].research.lang_name })
    : t("Write what is known about these companies again, each in the language it is described in: their business and the About, with the same facts and sources. {names}", { names: listOf(cs.map((c) => c.name)) }),
    { fresh: true, title: t("Rewrite {names} in their language", { names: listOf(cs.map((c) => c.name)) }) }), check);
}
// on a company's page: what is there is in another language than the company is described in
function languageBar(c) {
  const r = c.research;
  if (!wrongLanguage(c)) return null;
  return h("div", { class: "note-bar", id: "company-language" }, icon("translate"),
    h("span", { class: "nb-text" }, t("This is in {now}. {company} is described in {lang}: {why}.", { now: r.rewrite_name, company: c.name, lang: r.lang_name, why: researchWhy(r) })),
    h("button", { class: "btn sm", "data-ai": aiKey("rewrite", [c]), disabled: !ui.chat.available, onclick: () => askRewrite([c]) }, icon("sparkle"), t("Ask AI to write it in {lang}", { lang: r.lang_name })));
}
// over the companies table: every company described in another language, rewritten at once
function languagesBar(cs) {
  const wrong = cs.filter(wrongLanguage);
  if (!wrong.length) return null;
  return h("div", { class: "note-bar", id: "hunt-languages" }, icon("translate"),
    h("span", { class: "nb-text", title: t("A company is described in the language of where you apply to it, else of its headquarters, when your resume is written in that language; else in English.") },
      t("Described in another language than theirs: {names}.", { names: listOf(wrong.map((c) => c.name)) })),
    h("button", { class: "btn sm", "data-ai": aiKey("rewrite", wrong), disabled: !ui.chat.available, onclick: () => askRewrite(wrong) }, icon("sparkle"), t("Ask AI to rewrite them")));
}

// the program couldn't read a role's page: the AI reads it, and the role's description is where it shows it did
function askRead(a, c) {
  const before = a.jd || "";
  const check = huntCheck((d) => {
    const now = d.applications.find((x) => x.id === a.id);
    if (!now) return null;
    if (now.jd && now.jd !== before) return { ok: true, say: t("The job description of {role} is filled in", { role: now.role }) };
    return { ok: false, say: t("The job description of {role} is still not filled in", { role: now.role }),
      again: t("The job description of {role} at {company} is still not filled in. Read {url} again and keep its text with jd, or tell me why the page can't be read.", { role: now.role, company: c.name, url: now.url }) };
  });
  aiRun("read:" + a.id, () => sendChat(t("Read the posting at {url} and fill in {role} at {company}: its job description, location and apply-by date.", { url: a.url, role: a.role, company: c.name }), { fresh: true, title: t("Read the posting of {role} at {company}", { role: a.role, company: c.name }) }), check);
}

// Claude researches each company and fills every field (docs/JOB_HUNT.md, 2026-10-18); one message each, queued in one chat
// the fields "fill in" asks for, as the company page names them; the first four carry a source each (hunt.py set-company)
const fillFields = () => [["industries", t("Industry")], ["industry", t("Business"), true], ["facts", t("Strength")], ["hq", t("Headquarters"), true],
  ["places", t("Hires in")], ["sites", t("Its careers sites")], ["logo", t("Logo")], ["about", t("About")]];
function unfilled(c) {
  // its strength: whether it is listed, and at least one thing that says how big it is (each figure carries its own source)
  const f = c.facts || {};
  const has = (k) => { const v = c[k]; return k === "facts" ? !!f.listed && !!(f.employees || f.cap || f.valuation || f.revenue || f.funding) : k === "about" ? !!(v && v.summary) : Array.isArray(v) ? v.length > 0 : !!v; };
  const own = (k) => (c.kept || []).includes(k);   // the user's: the AI leaves it, so it is never missing
  return { empty: fillFields().filter(([k]) => !own(k) && !has(k)).map(([, l]) => l),
    unsourced: fillFields().filter(([k, , src]) => src && !own(k) && has(k) && !(c.sources || {})[k]).map(([, l]) => l) };
}
// adding: the companies were just added (the chat is named "<company> 添加"), else asked to fill in again
function askFill(cs, { adding = false } = {}) {
  if (!ui.chat.available) return;
  const ids = cs.map((c) => c.id);
  const check = huntCheck((d) => {
    const gaps = huntOf(d, ids).flatMap((c) => {
      const u = unfilled(c);
      // its roles are part of the job: a site the scan still can't read, or no site at all, is not done
      const ps = c.postings || {};
      return [u.empty.length && t("{company}: still empty: {fields}", { company: c.name, fields: listOf(u.empty) }),
        u.unsourced.length && t("{company}: no source for {fields}", { company: c.name, fields: listOf(u.unsourced) }),
        ps.needs === "claude" && t("{company}: its roles aren't in: the scan still can't read {sites}",
          { company: c.name, sites: listOf((ps.unrouted || []).map(siteName)) || t("a careers site") }),
        ps.needs === "sites" && t("{company}: no careers site to bring its roles in from", { company: c.name }),
        // a site under another name with nothing said of whose it is: it may be another company's (2026-11-24)
        (ps.owner_missing || []).length && t("{company}: not said who runs {sites}, under another domain than the company's",
          { company: c.name, sites: listOf(ps.owner_missing.map(siteName)) })].filter(Boolean);
    });
    if (!gaps.length) return { ok: true, say: t("Filled in, each with a source, and its roles brought in: {names}", { names: listOf(huntOf(d, ids).map((c) => c.name)) }) };
    // the proof that a site lists no roles is kept with `no-list`, the only place this check can see it: written in
    // the chat alone, the same request came back (连尚网络, 2026-11-24)
    return { ok: false, say: gaps.join("\n"),
      again: t("Some of it is still not done. {gaps}. Fill each field in with a source and bring its roles in (learn every site the scan can't read), or tell me which step failed and the error you got.", { gaps: gaps.join("; ") })
        + " " + t("A site shown to list no roles is recorded with `hunt.py no-list` and its evidence; a site under another domain needs \"owner\" and \"owner_source\" in `fill`, or comes out.") };
  }, ids);
  // one click does the whole company (2026-11-04: getting a company's information never takes two
  // clicks): its fields, its careers sites, every site the scan can't read learnt, and its roles brought in
  const title = adding ? t("Add {company}", { company: listOf(cs.map((c) => c.name)) }) : t("Fill in {names}", { names: listOf(cs.map((c) => c.name)) });
  aiRun(aiKey("fill", cs), async () => {
    let ok = false;
    let fresh = true;   // one new chat for them all: the rest queue in it
    for (const c of cs) {
      // the window has written its row before the chat starts: told nothing, the AI found it on the list and said
      // the company "was already there" (小米集团, 2026-11-09). Kept short (2026-11-10): the check below names
      // any field left empty, so the prompt doesn't list them
      const fill = adding ? t("Fill in {company} ({id}), which the user has just added: every field, each with a source.", { company: c.name, id: c.id })
        : t("Fill in {company} ({id}): every field, each with a source.", { company: c.name, id: c.id });
      ok = await sendChat(fill + " " + t("Then bring its open roles in, learning any careers site the scan can't read and scanning again, until they're on the list or you've shown it has no careers site that lists roles."), { fresh, title }) || ok;
      fresh = false;
    }
    return ok;
  }, check);
}

// one place up or down from where the role is once the presses before this one are saved: a double click moves it two
let APPS_MOVING = Promise.resolve();
function moveApp(a, by) {
  APPS_MOVING = APPS_MOVING.then(async () => {
    const c = ((H.data && H.data.companies) || []).find((x) => x.id === a.company);
    const i = c ? (c.apps || []).findIndex((x) => x.id === a.id) : -1;
    if (i < 0 || !c.apps[i + by]) return;
    try { await api("PUT", `/api/hunt/apps/${encodeURIComponent(a.id)}`, { order: i + by + 1 }); }
    catch (e) { toast(e.message); }
    await loadHunt({ quiet: true });
  });
  return APPS_MOVING;
}


async function sendCompany(c, unsent) {
  const st = versionStatus(c.subset) || {};
  const label = subsetName(subsets().find((x) => x.id === c.subset)) || c.subset;
  const lines = [
    st.sent_same ? t("“{name}” goes out as v{n}, as it is now.", { name: label, n: vName(c.subset, st.sent_same) })
      : t("“{name}” is kept as v{n} first, so you'll always know what this site got.", { name: label, n: vNext(c.subset) }),
    t("{n} role is marked Applied: {roles}.", { n: unsent.length, roles: listOf(unsent.map((a) => a.role)) }, "{n} roles are marked Applied: {roles}."),
    H.data && H.data.tracker === "career-ops" && t("They also go into {name}'s tracker.", { name: jobsTool().name }),
  ].filter(Boolean);
  if (!(await modal({ title: t("Mark “{company}” as sent?", { company: c.name }), message: h("div", { class: "modal-lines" }, lines.map((l) => h("p", null, l))), ok: t("Mark as sent") }))) return;
  try {
    const r = await api("POST", `/api/hunt/companies/${encodeURIComponent(c.id)}/sent`, {});
    applyState(r);
    H.view = { company: r.company, applications: r.applications, events: r.events };
    toast(t("Sent with “{name}” v{n}", { name: label, n: r.name || r.n }));
    await loadHunt({ quiet: true });
  } catch (e) { toast(e.message, { ms: 9000 }); }
}

async function deleteCompany(c, n) {
  if (!(await modal({ title: t("Delete “{company}”?", { company: c.name }),
    message: n ? t("Its {n} application goes too. The versions that were sent stay with their subsets.", { n }, "Its {n} applications go too. The versions that were sent stay with their subsets.")
      : t("Nothing else is touched."), ok: t("Delete"), danger: true }))) return;
  try { await api("DELETE", `/api/hunt/companies/${encodeURIComponent(c.id)}`); }
  catch (e) { toast(e.message); return; }
  await setHuntTab("companies");
  loadHunt({ quiet: true });
}

// ================================================================ an application's page
async function editApp(id, fields, { repaint = true } = {}) {
  try {
    const v = await api("PUT", `/api/hunt/apps/${encodeURIComponent(id)}`, fields);
    if (H.page && H.page.id === id) H.view = v;   // the user may be on another page by now
    if (repaint) paintHunt();
    loadHunt({ quiet: true });
    return true;
  } catch (e) { toast(e.message); if (repaint) paintHunt(); return false; }
}

function appPage(v) {
  const a = v.application;
  const c = v.company;
  const save = (key) => (val) => editApp(a.id, { [key]: val }, { repaint: false }).then((ok) => {
    if (ok && key === "role") { const hd = $(".hunt-wrap .ed-head h1 .r"); if (hd) hd.textContent = val; }
    return ok;
  });
  const status = uiSelect({ id: "app-status", label: t("Status"), value: a.status, marks: true, cls: "st-select",
    options: ((H.data && H.data.states) || []).map((s) => ({ value: s.id, label: huntState(s.id), mark: () => huntMark(s.id) })),
    onChange: (val) => setAppStatus(a, val) });
  const channel = uiSeg(Object.entries(HCHANNELS).map(([value, label]) => ({ value, label: t(label) })), a.channel || "site",
    (val) => editApp(a.id, { channel: val, ...(val === "platform" && !a.platform && platformSites().length ? { platform: platformSites()[0].id } : {}) }), { cls: "sm", label: t("How") });
  const plat = a.channel === "platform" && uiSelect({ id: "app-platform", label: t("Platform"), value: a.platform || null, placeholder: t("Pick a platform"),
    options: platformSites().map((s) => ({ value: s.id, label: s.name })), onChange: (val) => editApp(a.id, { platform: val }) });
  const subId = a.subset || c.subset || null;
  const pick = uiSelect({ id: "app-subset", label: t("Subset"), value: a.subset || null,
    placeholder: c.subset ? t("Like the company: {name}", { name: subsetName(subsets().find((x) => x.id === c.subset)) || c.subset }) : t("Pick a subset"),
    options: subsets().filter((x) => x.id !== ALL).map((x) => ({ value: x.id, label: subsetName(x) })),
    onChange: (val) => editApp(a.id, { subset: val }) });
  return [
    backTo("apps", { label: c.name, go: () => openHunt("company", c.id) }, a.role),
    h("div", { class: "ed-head" }, h("h1", null, h("span", { class: "co" }, c.name, " / "), h("span", { class: "r" }, a.role)),
      h("span", { class: "ed-acts" }, status.el,
      ivAppButton(a),
      h("button", { class: "btn icon ghost", title: t("More"), "aria-label": t("More"), onclick: (e) => openMenu(e.currentTarget, [
        a.url && { label: t("Open the role's page"), icon: "external", onClick: () => openInBrowser(a.url) },
        a.co_app && jobsReady() && { label: t("Its evaluation in {name}", { name: jobsTool().name }), icon: "bolt", onClick: () => openPosting(String(a.co_app)) },
        { label: t("What the AI changed"), icon: "history", onClick: () => historyModal({ target: a.id, name: `${c.name} / ${a.role}` }) },
        { label: t("Delete this application"), icon: "trash", danger: true, onClick: () => deleteApp(a) }], { align: "end" }) }, icon("more")))),
    progressCard(a, v.events),
    card(t("The role"), "", [
      h("div", { class: "grid2" }, hfield(t("Role"), a.role, save("role")), hfield(t("Link"), a.url, save("url"), { placeholder: "https://…", link: true })),
      huntTracks().length > 0 && h("div", { class: "field" }, h("label", null, t("Track")), appTrackPick(a).el),
      h("div", { class: "field", id: "app-places" }, h("label", null, t("Location")), placesEditor(a.places, (v) => { a.places = v; save("places")(v); }, { draft: "places:" + a.id })),
      hfield(t("Referral code"), a.referral, save("referral"), { placeholder: t("none: no referral") }),
      h("div", { class: "field" }, h("label", null, t("How it goes in")), h("div", { class: "row wrap" }, channel, plat && plat.el,
        a.channel === "site" && h("span", { class: "muted" }, t("choice {n} on {company}'s site", { n: a.order, company: c.name })))),
      hfield(t("Notes"), a.note, save("note"), { multiline: true }),
    ], { fold: "app-role" }),
    card(t("Job description"), jdSub(a, v.reading), [
      a.track_hint && h("div", { class: "note-bar", id: "app-track-hint" }, icon("layers"),
        h("span", { class: "nb-text" }, trackHintText(a)),
        h("button", { class: "btn sm", id: "app-track-move", onclick: () => editApp(a.id, { track: a.track_hint.track }) },
          t("Move to {track}", { track: trackLabel(a.track_hint.track) })),
        h("button", { class: "btn sm ghost", id: "app-track-keep", onclick: () => editApp(a.id, { track: KEEP_TRACK }) }, t("Keep it"))),
      (v.reading || {}).error && h("div", { class: "note-bar warn" }, icon("alert"),
        h("span", { class: "nb-text" }, t("Its page didn't read: {error}", { error: v.reading.error })),
        ui.chat.available && h("button", { class: "btn sm", "data-ai": "read:" + a.id, onclick: () => askRead(a, c) },
          icon("sparkle"), t("Ask AI to read it"))),
      h("div", { class: "field" }, h("textarea", { id: "app-jd", rows: 6, value: a.jd || "", spellcheck: "false", "aria-label": t("Job description"),
        placeholder: t("Paste the posting's text here: duties, requirements, pluses. Or send the AI its link or a screenshot."),
        onchange: (e) => { const val = e.target.value.trim(); if (val !== (a.jd || "")) { a.jd = val; a.jd_read = ""; editApp(a.id, { jd: val, jd_read: "" }, { repaint: false }).then(swapSkills); } } }, a.jd || "")),
      a.jd ? skillsField(a) : h("div", { id: "app-skills", hidden: true }),
    ], { actions: readButton(a, v.reading), fold: "app-jd" }),
    fitCard(a, c),
    card(t("Resume sent"), (a.sent || []).length ? t("{n} time", { n: a.sent.length }, "{n} times") : t("not yet"), [
      h("div", { class: "field" }, h("label", null, t("Goes out with")), h("div", { class: "su-subset" }, pick.el)),
      a.channel === "site" && h("p", { class: "card-p muted" }, t("To mark every role on {company}'s site at once, use the company's page.", { company: c.name })),
      h("div", { class: "row" },
        h("button", { class: "btn primary", id: "app-send", disabled: !subId, onclick: () => sendApp(a, subId) }, icon("check"),
          (a.sent || []).length ? t("Mark as sent again") : t("Mark as sent")),
        subId && subsets().some((x) => x.id === subId) && h("button", { class: "btn sm ghost", id: "app-resume", onclick: () => previewSubset(subId) }, icon("file"),
          t("Open “{name}” in Resume", { name: subsetName(subsets().find((x) => x.id === subId)) }))),
      (a.sent || []).length > 0 && h("div", { class: "su-sent" }, [...a.sent].reverse().map((x) => h("div", { class: "su-sent-row" },
        h("span", { class: "su-info" }, h("span", { class: "su-what" }, sentText(x)), h("span", { class: "su-when" }, fmtWhen(x.at))),
        h("button", { class: "btn sm ghost", onclick: () => showSent(x.subset, x.n) }, icon("history"), t("See what went out"))))),
    ], { fold: "app-sent" }),
  ];
}

// How well the role fits (2026-11-14: a first score with no AI, a closer one from the AI's reading after Want to apply):
// the rules' score (its description's skills found in the resume, jobhunt/rank.py) as soon as there is a description,
// and the AI's reading, asked for when the user chose Want to apply (askFit) or with the button here
function fitCard(a, c) {
  const f = a.fit, ai = a.fit_ai;
  const sub = (id) => subsetName(subsets().find((x) => x.id === id)) || id;
  const words = (label, xs, means) => xs && xs.length > 0 && h("div", { class: "af-line" }, h("span", { class: "af-k", title: means || null }, label),
    h("span", { class: "af-chips" }, xs.map((x) => h("span", { class: "af-chip" }, x))));
  const ask = ui.chat.available && a.jd && h("button", { class: "btn sm", id: "app-fit-ask", "data-ai": "fit:" + a.id, onclick: () => askFit(a, c) },
    icon("sparkle"), ai ? t("Ask AI again") : t("Ask AI to assess it"));
  const real = f && f.real != null && h("div", { class: "af-block", id: "app-fit-real" },
    h("p", { class: "af-head" }, h("span", { class: "af-score" + (f.real >= 60 ? " hi" : f.real < 30 ? " lo" : "") }, t("Mastery {n}%", { n: f.real })),
      h("span", { class: "af-src" }, t("from your skill levels, no AI"))),
    words(t("Proficient or above"), f.have, skillLevelMeans("strong")), words(t("Familiar"), f.working, skillLevelMeans("working")), words(t("Basic"), f.cant, skillLevelMeans("none")), words(t("Not rated yet"), f.unrated));
  return card(t("Match score"), ai ? t("AI: {n} / 100", { n: ai.score }) : f ? fitLabel(f) : t("not assessed yet"), [
    !a.jd && h("p", { class: "card-p muted", id: "app-fit-none" }, t("Its description is needed first: it is read from the role's page, or pasted above.")),
    a.jd && !f && h("p", { class: "card-p muted", id: "app-fit-rules-none" }, (a.subset || (a.tracks || []).length)
      ? t("Its description names too few skills to count, or no resume is set for it.") : t("Set the resume it goes out with, and its description is counted against it.")),
    f && h("div", { class: "af-block", id: "app-fit-rules" },
      h("p", { class: "af-head" }, h("span", { class: "af-score" + (f.score >= 60 ? " hi" : f.score < 30 ? " lo" : "") }, t("Coverage {n}%", { n: f.score })),
        h("span", { class: "af-src" }, t("its skills found in “{name}”, no AI", { name: sub(f.subset) }))),
      words(t("In your resume"), f.hit), words(t("Not in your resume"), f.miss),
      f.real == null && h("p", { class: "card-p muted", id: "app-fit-rate" }, t("Coverage says whether the resume passes a keyword screen, not whether you can do the work. Rate your skills under Skills in the resume, and how much of it you really have is shown here too."))),
    real,
    ai && h("div", { class: "af-block", id: "app-fit-ai" },
      h("p", { class: "af-head" }, h("span", { class: "af-score" + (ai.score >= 60 ? " hi" : ai.score < 30 ? " lo" : "") }, t("{n} / 100", { n: ai.score })),
        // one posting for several jobs (a general 研发岗, 2026-12-18): scored on its general screen, not one job's demands
        ai.scope === "broad" && h("span", { class: "af-scope", id: "app-fit-broad", title: t("One posting for several jobs, usually screened in general: scored on that screen") }, t("Broad posting")),
        h("span", { class: "af-src" }, t("read by AI against “{name}”, {date}", { name: sub(ai.subset || f && f.subset || ""), date: ai.at || "" }))),
      ai.scope === "broad" && ai.direction && words(t("Best-fitting direction"), [ai.direction]),
      ai.why && h("p", { class: "card-p af-why" }, ai.why),
      words(t("It has"), ai.have), words(t("It lacks"), ai.gaps)),
  ], { actions: ask || null, fold: "app-fit" });
}

// the window's AI reads the description against the resume and keeps its score on the role (hunt.py fit)
function askFit(a, c) {
  const before = (a.fit_ai || {}).at + "|" + (a.fit_ai || {}).score;
  const check = huntCheck((d) => {
    const now = d.applications.find((x) => x.id === a.id);
    if (!now) return null;
    const f = now.fit_ai;
    if (f && (f.at + "|" + f.score) !== before) return { ok: true, say: t("{role} is assessed: {n} / 100", { role: now.role, n: f.score }) };
    return { ok: false, say: t("{role} is not assessed yet", { role: now.role }),
      again: t("{role} at {company} still has no fit saved. Read its description and the resume it goes out with, then save the score with fit.", { role: now.role, company: c.name }) };
  });
  aiRun("fit:" + a.id, () => sendChat(t("Assess how well {role} at {company} fits me: read its description and the resume it goes out with, and save the score with fit.", { role: a.role, company: c.name }),
    { fresh: true, title: t("Fit of {role} at {company}", { role: a.role, company: c.name }) }), check);
}

// "-": the user kept the track its title gives it; its description's hint is not shown again
const KEEP_TRACK = "-";

function appTrackPick(a) {
  const own = huntTracks().some((tr) => tr.id === a.track);
  const byTitle = own ? [] : (a.tracks || []).map(trackLabel).filter(Boolean);
  return uiSelect({ id: "app-track", label: t("Track"), value: own ? a.track : null,
    placeholder: byTitle.length ? t("By its title: {names}", { names: listOf(byTitle) }) : t("In none of your tracks"),
    options: [...(own ? [{ value: "", label: t("By its title") }] : []), ...huntTracks().map((tr) => ({ value: tr.id, label: trackName(tr) }))],
    onChange: (val) => editApp(a.id, { track: val }) });
}

// the skills its description asks for, worked out by rules when it was read; a wrong one is taken off, a missing
// one typed in, and the role keeps what the user left until a new description comes in
// the skills of the role now on the page, put in place of the ones shown: the rest of the page, and what is being
// typed in it, stays as it is; so does a skill half typed (one typed while a removal was being saved was lost: CI,
// 2026-12-23)
function swapSkills() {
  const old = $("#app-skills");
  if (!old) return;
  const here = old.contains(document.activeElement);
  repaintKeeping(old.parentElement, () => {
    const now = $("#app-skills"), a = H.view && H.view.application;
    if (now && a) now.replaceWith(a.jd ? skillsField(a) : h("div", { id: "app-skills", hidden: true }));
  });
  const box = $("#app-skill-add");
  if (here && box && document.activeElement === document.body) box.focus();   // the ✕ pressed went with its skill
}

// each change shows at once and is saved after the one before it. Until they are saved the list is the one here: a
// skill added before a removal had come back was worked out from the old list, and brought the removed one back
const SKILL_EDITS = { now: {}, saving: Promise.resolve() };
function editSkills(a, change) {
  const xs = SKILL_EDITS.now[a.id] = change(SKILL_EDITS.now[a.id] || a.skills || []);
  swapSkills();
  SKILL_EDITS.saving = SKILL_EDITS.saving.then(() => editApp(a.id, { skills: xs }, { repaint: false })).then(() => {
    if (SKILL_EDITS.now[a.id] !== xs) return;   // another change is on its way
    delete SKILL_EDITS.now[a.id];
    swapSkills();
  });
}

function skillsField(a) {
  const skills = SKILL_EDITS.now[a.id] || a.skills || [];
  const add = h("input", { type: "text", class: "sk-add", id: "app-skill-add", "data-draft": "skill:" + a.id, placeholder: t("Add a skill"), "aria-label": t("Add a skill"),
    onkeydown: (e) => {
      if (e.key !== "Enter" || e.isComposing) return;
      const x = e.target.value.trim();
      e.target.value = "";
      if (x && !skills.some((s) => s.toLowerCase() === x.toLowerCase())) editSkills(a, (now) => [...now, x]);
    } });
  return h("div", { class: "field", id: "app-skills" },
    h("label", { for: "app-skill-add" }, t("Skills it asks for"), h("span", { class: "hint" }, t("from its description, no AI"))),
    h("div", { class: "sk-list" },
      skills.map((x) => h("span", { class: "sk-chip" }, h("span", { class: "sk-name" }, x),
        h("button", { type: "button", class: "sk-x", title: t("Not a skill it asks for"), "aria-label": t("Remove {name}", { name: x }),
          onclick: () => editSkills(a, (now) => now.filter((s) => s !== x)) }, icon("x")))),
      add));
}

// the role's page, read for its description (jobhunt/reader.py): what the card says about it, and the button
function jdSub(a, reading) {
  if ((reading || {}).running) return h("span", { class: "fs-status" }, h("span", { class: "spin" }), t("Reading its page…"));
  if (a.jd && a.jd_read) return t("read from its page {date}", { date: a.jd_read });
  // folded, the card shows only this line: a page that didn't read must not pass for one never tried
  if (!a.jd && (reading || {}).error) return h("span", { class: "fs-status bad" }, icon("alert"), t("Its page didn't read"));
  return a.jd ? "" : t("not kept yet");
}

function readButton(a, reading) {
  const link = /^https?:\/\//.test(a.url || "");
  return h("button", { class: "btn sm", id: "app-read", disabled: !link || !!(reading || {}).running,
    title: link ? a.url : t("Give the role its link first"), onclick: () => readPosting(a) },
  icon("refresh"), a.jd ? t("Read its page again") : t("Fill in from its page"));
}

async function readPosting(a) {
  if (a.jd && !(await modal({ title: t("Replace the job description?"),
    message: t("The description here is replaced by the one on its page now. The location and the apply-by date are only filled where they are empty."),
    ok: t("Replace with its page"), danger: true }))) return;   // what was pasted or edited here is gone: no undo
  try {
    H.view = await api("POST", `/api/hunt/apps/${encodeURIComponent(a.id)}/read`, { replace: true });
    paintHunt();
  } catch (e) { toast(e.message); }
}

async function setAppStatus(a, status) {
  try {
    H.view = await api("POST", `/api/hunt/apps/${encodeURIComponent(a.id)}/status`, { status });
    paintHunt();
    loadHunt({ quiet: true });
  } catch (e) { toast(e.message); }
}

async function addAppNote(a, text, on) {
  if (!text.trim()) { const el = $("#app-note-new"); if (el) el.focus(); return; }
  try {
    H.view = await api("POST", `/api/hunt/apps/${encodeURIComponent(a.id)}/note`, { note: text, on: on === today() ? "" : on });
    delete H.notes[a.id];
    H.adding = null;
    paintHunt();
    loadHunt({ quiet: true });
  } catch (e) { toast(e.message); }
}

async function sendApp(a, subId) {
  const st = versionStatus(subId) || {};
  const label = subsetName(subsets().find((x) => x.id === subId)) || subId;
  const msg = st.sent_same ? t("“{name}” goes out as v{n}, as it is now.", { name: label, n: vName(subId, st.sent_same) })
    : t("“{name}” is kept as v{n} first, so you'll always know what this posting got.", { name: label, n: vNext(subId) });
  if (!(await modal({ title: t("Mark this application as sent?"), message: msg, ok: t("Mark as sent") }))) return;
  try {
    const r = await api("POST", `/api/hunt/apps/${encodeURIComponent(a.id)}/sent`, { subset: subId });
    applyState(r);
    H.view = { application: r.application, company: r.company, events: r.events };
    toast(t("Sent with “{name}” v{n}", { name: label, n: r.name || r.n }));
    paintHunt();
    loadHunt({ quiet: true });
  } catch (e) { toast(e.message, { ms: 9000 }); }
}

async function deleteApp(a) {
  if (!(await modal({ title: t("Delete “{role}”?", { role: a.role }), message: t("Its timeline goes from this page. The versions that were sent stay with their subsets."),
    ok: t("Delete"), danger: true }))) return;
  try { await api("DELETE", `/api/hunt/apps/${encodeURIComponent(a.id)}`); }
  catch (e) { toast(e.message); return; }
  await setHuntTab("apps");
  loadHunt({ quiet: true });
}

// ================================================================ the timeline (newest first)
// each line can be corrected (2026-12-18: an offer received yesterday, put in today, is dated yesterday): when it
// happened and what it says; a note the user wrote can also be deleted
// `also`: other dated lines to lay among them ([{at, line()}]: the rounds that are over)
function timeline(events, apps, also = []) {
  if (!events.length && !also.length) return h("p", { class: "muted card-p" }, t("Nothing yet."));
  const roles = Object.fromEntries(apps.map((a) => [a.id, a.role]));
  const many = apps.length > 1;
  const url = (e) => `/api/hunt/apps/${encodeURIComponent(e.app)}/events/${e.n}`;
  const head = (e) => [
    many && roles[e.app] && h("b", null, roles[e.app]),
    e.kind === "status" ? h("span", null, hChip(e.from), " → ", hChip(e.to))
      : e.kind === "created" ? h("span", null, t("Added as {status}", { status: huntState(e.to) }))
      : e.kind === "sent" ? h("span", null, t("Went out: {what}", { what: sentNote(e.note) }), e.from !== e.to ? [" · ", hChip(e.to)] : null)
      : null];
  const editor = (e) => {
    const day = pickerField("date", { cls: "tl-day", value: e.at.slice(0, 10), label: t("Date") });
    const time = pickerField("time", { cls: "tl-time", value: e.at.endsWith("T00:00:00") ? "" : e.at.slice(11, 16), label: t("Time") });
    const prose = e.kind !== "sent";
    const note = prose && h("textarea", { rows: 2, class: "tl-note-edit", spellcheck: "false", "aria-label": t("Notes"),
      placeholder: e.kind === "note" ? t("What happened? e.g. 笔试已交") : t("Notes (optional)") }, e.note || "");
    const save = async () => {
      if (!day.value) { day.focus(); return; }
      if (e.kind === "note" && !note.value.trim()) { note.focus(); return; }
      try {
        H.view = await api("PUT", url(e), { was: e.at, on: day.value + (time.value ? " " + time.value : ""), ...(prose ? { note: note.value } : {}) });
        H.editing = null;
        paintHunt();
        loadHunt({ quiet: true });
      } catch (err) { toast(err.message); }
    };
    // the text (or, with none, the date) is ready to type
    if (note) setTimeout(() => { if (note.isConnected) { note.focus(); note.setSelectionRange(note.value.length, note.value.length); } });
    else setTimeout(() => { if (day.isConnected) day.focus(); });
    return h("div", { class: "tl-edit", onkeydown: formKeys(save, () => { H.editing = null; paintHunt(); }) }, head(e).some(Boolean) && h("div", { class: "tl-head" }, head(e)), note,
      h("div", { class: "row" }, day, time, h("span", { class: "spacer" }),
        h("button", { class: "btn sm ghost", onclick: () => { H.editing = null; paintHunt(); } }, t("Cancel")),
        h("button", { class: "btn sm primary", "data-tl-save": "", onclick: save }, t("Save"))));
  };
  const remove = async (e) => {
    if (!(await modal({ title: t("Delete this note?"), message: e.note, ok: t("Delete"), danger: true }))) return;
    try {
      H.view = await api("DELETE", url(e) + "?was=" + encodeURIComponent(e.at));
      paintHunt();
      loadHunt({ quiet: true });
    } catch (err) { toast(err.message); }
  };
  const line = (e) => h("li", { class: "tl-" + e.kind + (H.editing === "ev:" + e.n ? " editing" : ""), "data-n": e.n },
    h("span", { class: "tl-dot" }),
    H.editing === "ev:" + e.n ? editor(e) : h("div", { class: "tl-body" },
      h("div", { class: "tl-head" }, head(e),
        h("span", { class: "tl-when", title: e.at }, bookedWhen(e.at.endsWith("T00:00:00") ? e.at.slice(0, 10) : e.at.slice(0, 16).replace("T", " "))),
        e.source === "chat" && h("span", { class: "tl-src" }, t("by AI"))),
      e.note && e.kind !== "sent" && h("div", { class: "tl-note" }, e.note)),
    H.editing !== "ev:" + e.n && e.n && h("span", { class: "tl-acts" },
      h("button", { class: "btn icon sm ghost", title: t("Edit"), "aria-label": t("Edit"), onclick: () => { H.editing = "ev:" + e.n; paintHunt(); } }, icon("pen")),
      e.kind === "note" && h("button", { class: "btn icon sm ghost", title: t("Delete"), "aria-label": t("Delete"), onclick: () => remove(e) }, icon("trash"))));
  // the events keep the order they are in; each other line goes before the first that is not later than it
  const rest = [...also].sort((x, y) => y.at.localeCompare(x.at));
  const out = [];
  for (const e of [...events].reverse()) {
    while (rest.length && rest[0].at.replace(" ", "T") >= e.at.slice(0, rest[0].at.length)) out.push(rest.shift().line());
    out.push(line(e));
  }
  return h("ol", { class: "timeline" }, out, rest.map((x) => x.line()));
}

// ================================================================ Settings: which tracker the applications go into (saved on Done)
let pendingTracker, pendingDaily;
function trackerField() {
  const name = jobsTool().name;
  const box = h("div", { class: "set-lines", id: "tracker-settings" });
  const paint = () => keepFocus(box, () => {
    const d = H.data || {};
    const v = pendingTracker || d.tracker || "studio";
    // with career-ops off (Settings → Plugins) there is one tracker, so no choice to show
    const co = jobsOn() && jobsPending.on !== false;
    const daily = pendingDaily ?? ((d.scan || {}).daily === true);   // off until the user turns it on
    box.replaceChildren(
      setSwitch(daily, () => { pendingDaily = !daily; paint(); settingsSave(); }, t("Scan the companies' sites once a day, when the window opens"),
        t("by their providers and recorded routes; never AI, so a site with no scan route is left out"), { id: "daily-scan" }),
      setGroup(t("Applications tracker"), t("Where the roles you send go; the Applying workspace shows Resume Studio's either way"),
        ...(co ? [radioGroup(t("Applications tracker"), [
          { value: "studio", label: t("Resume Studio"), note: t("Everything stays in Resume Studio's own tracker, next to your data file. {name} keeps its own rows.", { name }) },
          { value: "career-ops", label: name, note: d.career_ops ? t("Roles you mark as sent also get a row in {name}'s tracker (its pipeline, follow-ups and stats see them).", { name })
            : t("{name} isn't connected yet: roles go into Resume Studio's tracker until it is.", { name }) }], v,
        (x) => { pendingTracker = x; paint(); settingsSave(); }, (o) => [h("span", { class: "set-dot" }), setText(o.label, o.note)], "set-list")]
          : [h("p", { class: "settings-note" }, t("Resume Studio's own tracker, next to your data file. Turn on {name} under Plugins to send rows to its tracker too.", { name }))])));
  });
  paint();
  if (!H.data) loadHunt({ quiet: true }).then(paint);
  return box;
}
async function applyTracker() {
  if (pendingDaily !== undefined) {
    const v = pendingDaily;
    await api("PUT", "/api/hunt/scan-settings", { daily: v });
    if (pendingDaily === v) pendingDaily = undefined;
    if (H.data && H.data.scan) H.data.scan.daily = v;
  }
  if (pendingTracker === undefined) return;
  const v = pendingTracker;
  if (!H.data || v !== H.data.tracker) {
    const r = await api("PUT", "/api/hunt/settings", { tracker: v });
    if (H.data) H.data.tracker = r.tracker;
  }
  if (pendingTracker === v) pendingTracker = undefined;
}


// ================================================================ personal information (个人信息)
// What careers sites ask beyond the resume (政治面貌, 证件号码, 紧急联系人…): the user's own information, so it is a
// page of the resume workspace, grouped by what each field is about. One answer per field for every site
// (autofill/facts.py); a field a site asked that nothing knew is added to its group by itself; a field whose answer
// differs by company is answered on each company's page instead.
const FX = {
  data: null, error: "", stale: false,
  adding: null, justOpened: false,   // the group a field is being added to
  newRel: null,          // a relative being added: on screen until the company is picked
  unsaved: new Map(),    // field -> {v, going}: an answer on its way, or refused: it stays in its field, marked, and goes again once the field is left
  rels: null,            // the same for the relatives' list: {list, going}
  relSaves: Promise.resolve(),   // one after another: the newest list is the one that stays
};

async function loadFacts() {
  const was = FX.data;
  FX.stale = false;
  try { FX.data = await api("GET", "/api/facts"); FX.error = ""; }
  catch (e) { FX.error = e.message; if (!FX.data) repaintFacts(); return; }
  if (!was || JSON.stringify(was) !== JSON.stringify(FX.data)) repaintFacts();
}

// the companies to choose from are the tables': read again while the page shows them, else when it opens
let factsTimer = 0;
function factsAfterHunt() {
  if (!FX.data) return;
  if (!(W.ws === "resume" && ui.sel.kind === "details")) { FX.stale = true; return; }
  clearTimeout(factsTimer);
  factsTimer = setTimeout(loadFacts, 400);
}

// the page, or the company page that shows a company's own answers, drawn again where it is shown
function repaintFacts() {
  if (W.ws === "resume" && ui.sel.kind === "details") repaintKeeping($("#editor"), () => paintEditor({ keepScroll: true }));
  else if (W.ws === "fill" && H.page && H.page.kind === "company") paintHunt();
  else if (W.ws === "fill" && H.page && H.page.kind === "platform" && fillView()) paintFill();
  if (W.ws === "resume") renderLibrary();
}

// after an answer typed in: the field's look follows, the page is not drawn anew (the typing stays)
function refreshFactLooks() {
  for (const f of FX.data.fields) {
    const el = document.querySelector(`#editor [data-fact="${CSS.escape(f.id)}"]`);
    if (el) el.classList.toggle("fx-empty", !(f.value || f.per_company));
  }
}

async function factsCall(method, url, body, { repaint = true } = {}) {
  try {
    FX.data = await api(method, url, body);
    if (repaint) repaintFacts(); else if (W.ws === "resume") refreshFactLooks();
    return FX.data;
  } catch (e) { toast(e.message, { warn: true }); repaintFacts(); return null; }
}
const setFact = (id, body, opts) => factsCall("PUT", "/api/facts/" + encodeURIComponent(id), body, opts);
const listSep = () => (/^(zh|ja)/.test(document.documentElement.lang || "") ? "、" : ", ");
const factName = (f) => (f.preset ? t(f.name) : f.name);

// an answer typed in: refused by the server, it stays as typed
async function saveAnswer(key, v, save) {
  const mine = { v, going: true }, marked = FX.unsaved.has(key);
  FX.unsaved.set(key, mine);
  const r = await save(v, true);
  if (FX.unsaved.get(key) !== mine) return;   // answered anew meanwhile
  if (r) FX.unsaved.delete(key); else mine.going = false;
  if (!r || marked) whenReleased(repaintFacts);
}
const notSaved = (key) => { const u = FX.unsaved.get(key); return !!u && !u.going; };
const unsavedMark = (on) => on && h("span", { class: "hint hf-unsaved", role: "status" }, t("Not saved"));

// `co`: the company whose own answer this is (its page), else the answer for every site
function factControl(f, value, co = "") {
  const id = "fact-" + f.id + (co ? "-co" : ""), key = co + "|" + f.id;
  const url = co ? "/api/facts-company/" + encodeURIComponent(co) : "/api/facts/" + encodeURIComponent(f.id);
  const body = (v) => (co ? { field: f.id, value: v } : { value: v });
  const save = (v, typed) => factsCall("PUT", url, body(v), { repaint: !typed });
  if (f.kind === "choice") {
    return uiSelect({ id, label: factName(f), value: value || "", search: !f.preset || f.options.length > 8,
      searchPlaceholder: t("Search"), create: !f.preset, placeholder: t("Not answered"),
      options: [{ value: "", label: t("Not answered") }, ...f.options.map((o) => ({ value: o, label: o }))],
      onChange: (v) => save(v, false) }).el;
  }
  if (f.kind === "date") {
    // picked from a calendar, never typed (the same panel look as the resume's months)
    const btn = h("button", { type: "button", id, class: "select month-pick fx-date", "aria-haspopup": "dialog", "aria-label": factName(f) });
    const paint = () => {
      const d = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || "");
      const text = d ? new Intl.DateTimeFormat(document.documentElement.lang || "en", { dateStyle: "long" }).format(new Date(+d[1], +d[2] - 1, +d[3]))
        : value || t("Pick a date");
      btn.replaceChildren(icon("calendar"), h("span", { class: "sel-label" + (value ? "" : " ph") }, text), icon("chev"));
    };
    paint();
    btn.onclick = () => (Float.cur && Float.cur.anchor === btn ? closeFloat()
      : openDatePicker(btn, factName(f), value || "", (v) => { if (v !== (value || "")) { value = v; paint(); save(v, true); } }));
    return btn;
  }
  let shown = FX.unsaved.has(key) ? FX.unsaved.get(key).v : value || "";
  const box = h("input", { id, type: "text", class: notSaved(key) ? "unsaved" : null, value: shown, spellcheck: "false", autocomplete: "off", placeholder: f.example ? t(f.example) : t("Not answered"),
    onchange: () => { const v = box.value.trim(); if (v !== shown) { shown = v; saveAnswer(key, v, save); } },
    onblur: () => { if (!repainting && notSaved(key)) saveAnswer(key, box.value.trim(), save); } });
  // the window closed or reloaded with the cursor still in the box
  box.saveNow = () => { if (box.value.trim() !== shown || notSaved(key)) lastSave(url, body(box.value.trim())); };
  return box;
}

// a field taken in can be told what kind of answer it takes; a preset's kind is fixed
const factKinds = () => [{ id: "text", label: t("Text"), icon: "text" }, { id: "choice", label: t("Single choice"), icon: "list" }, { id: "date", label: t("Date"), icon: "calendar" }];

function factMenu(f, btn) {
  const groups = FX.data.groups.filter((g) => g.id !== f.group);
  openMenu(btn, [
    { header: t("Move to") },
    ...groups.map((g) => ({ label: t(g.name), icon: "folder", onClick: () => setFact(f.id, { group: g.id }) })),
    "sep",
    { label: f.per_company ? t("Answer once for every company") : t("Answer on each company's page"), icon: f.per_company ? "check" : "briefcase",
      tip: t("For questions whose answer differs by company, such as the city or role you want there"),
      onClick: () => setFact(f.id, { per_company: !f.per_company }) },
    !f.preset && "sep",
    !f.preset && { header: t("Answer type") },
    ...(f.preset ? [] : factKinds().map((k) => ({ label: k.label, icon: f.kind === k.id ? "check" : k.icon, disabled: f.kind === k.id,
      onClick: () => setFact(f.id, { kind: k.id }) }))),
    !f.preset && "sep",
    !f.preset && { label: t("Remove this field"), icon: "trash", danger: true, onClick: () => removeFact(f) },
  ], { align: "end" });
}

// an answer goes with its field and can't be brought back: asked first (a field never answered goes at once)
async function removeFact(f) {
  const answered = f.value || Object.values(FX.data.by_company).some((a) => a[f.id]);
  if (answered && !(await modal({ title: t("Remove “{name}”?", { name: factName(f) }), danger: true, ok: t("Remove"),
    message: t("Its answer is removed with it and is no longer filled in on any site. This cannot be undone.") }))) return;
  factsCall("DELETE", "/api/facts/" + encodeURIComponent(f.id));
}

function factField(f) {
  const nCo = Object.values(FX.data.by_company).filter((a) => a[f.id]).length;
  const hint = f.sensitive ? t("Not shown to the AI") : "";
  const more = h("button", { type: "button", class: "btn icon sm ghost fx-more", "aria-label": t("Options for “{name}”", { name: factName(f) }),
    onclick: (e) => factMenu(f, e.currentTarget) }, icon("more"));
  return h("div", { class: "field fx-field" + (f.value || f.per_company ? "" : " fx-empty"), "data-fact": f.id },
    h("label", { for: "fact-" + f.id, title: f.sensitive ? t("Typed into sites by Resume Studio itself; never shown to the AI") : null },
      f.sensitive && icon("shield"), h("span", { class: "fx-name" }, factName(f)), hint && h("span", { class: "hint" }, hint), unsavedMark(notSaved("|" + f.id)), more),
    f.per_company
      ? h("div", { class: "fx-percompany" }, icon("briefcase"), h("span", null, nCo
        ? t("Answered on {n} company's page", { n: nCo }, "Answered on {n} companies' pages") : t("Answered on each company's page")))
      : factControl(f, f.value));
}

function addFactRow(group) {
  const input = h("input", { id: "fx-new", "data-draft": "fact:" + group, type: "text", placeholder: t("Field name, e.g. English level"), autocomplete: "off",
    onkeydown: (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); add(); } else if (e.key === "Escape") { FX.adding = null; repaintFacts(); } } });
  async function add() {
    const name = input.value.trim();
    if (!name) { input.focus(); return; }
    if (FX.addingNow) return;   // the second press of a double click
    FX.addingNow = true;
    try { if (await factsCall("POST", "/api/facts", { name, group }, { repaint: false })) FX.adding = null; }
    finally { FX.addingNow = false; }
    repaintFacts();
  }
  // the row opened: ready to type in; drawn anew while the user types elsewhere, it leaves the cursor there
  const opened = FX.justOpened;
  FX.justOpened = false;
  requestAnimationFrame(() => { if (opened || !document.activeElement || document.activeElement === document.body) input.focus(); });
  return h("div", { class: "fx-new-row" }, input,
    h("button", { type: "button", class: "btn sm primary", onclick: add }, t("Add")),
    h("button", { type: "button", class: "btn sm ghost", onclick: () => { FX.adding = null; repaintFacts(); } }, t("Cancel")));
}

function relativesCard() {
  const r = FX.data.relatives;
  const companies = FX.data.companies;
  // the list as the user has it: on its way to the server, or refused by it, it stays as typed
  const save = (list) => {
    const mine = { list, going: true };
    FX.rels = mine;
    const run = async () => {
      const out = await factsCall("PUT", "/api/facts-relatives", { entries: list });
      if (FX.rels !== mine) return out;   // changed again meanwhile: that save says how it stands
      if (out) FX.rels = null; else mine.going = false;
      whenReleased(repaintFacts);
      return out;
    };
    FX.relSaves = FX.relSaves.then(run, run);
    return FX.relSaves;
  };
  const listed = () => (FX.rels ? FX.rels.list : FX.data.relatives.entries);
  const refused = !!FX.rels && !FX.rels.going;
  const entries = listed().map((e) => ({ ...e }));
  // a row being added: on screen until its company is picked (the list keeps only rows with a company)
  if (FX.newRel) entries.push(FX.newRel);
  const rows = entries.map((e, n) => {
    const isNew = e === FX.newRel;
    const marked = (key) => refused && !isNew && (e[key] || "") !== ((r.entries[n] || {})[key] || "");
    const pick = uiSelect({ id: "rel-co-" + n, label: t("Company"), value: e.company || e.company_name || "", search: true,
      searchPlaceholder: t("Search"), create: true, placeholder: t("Choose a company"),
      options: companies.map((c) => ({ value: c.id, label: c.name })),
      onChange: (v) => {
        const c = companies.find((x) => x.id === v);
        const row = { ...e, company: c ? c.id : "", company_name: c ? c.name : v };
        const list = isNew ? [...listed(), row] : listed().map((x, i) => (i === n ? row : x));
        if (isNew) FX.newRel = null;
        save(list);
      } });
    const text = (key, label, ph) => {
      const put = (v) => { e[key] = v; save(listed().map((x, i) => (i === n ? { ...x, [key]: v } : x))); };
      return h("div", { class: "field" }, h("label", { for: `rel-${key}-${n}` }, label, unsavedMark(marked(key))),
        h("input", { type: "text", id: `rel-${key}-${n}`, class: marked(key) ? "unsaved" : null, value: e[key] || "", placeholder: ph, autocomplete: "off", "aria-label": label,
          oninput: isNew ? (ev) => { e[key] = ev.target.value; } : null,
          onchange: isNew ? null : (ev) => put(ev.target.value.trim()),
          onblur: isNew ? null : (ev) => { if (!repainting && marked(key) && FX.rels && !FX.rels.going) put(ev.target.value.trim()); } }));
    };
    return h("div", { class: "fx-rel" },
      h("div", { class: "field" }, h("label", null, t("Company"), unsavedMark(marked("company_name"))), pick.el),
      text("relation", t("Relation"), t("e.g. Father")), text("name", t("Relative's name"), ""), text("position", t("Position"), ""),
      h("button", { type: "button", class: "btn icon sm ghost fx-remove", "aria-label": t("Remove this company"),
        onclick: async () => {
          if (isNew) { FX.newRel = null; repaintFacts(); return; }
          if (!(await save(listed().filter((_, i) => i !== n)))) return;
          toast(t("“{name}” has been removed", { name: e.company_name || pick.el.textContent }), { ms: 7000,
            action: { label: t("Undo"), fn: () => save([...listed().slice(0, n), e, ...listed().slice(n)]) } });
        } }, icon("x")));
  });
  const done = h("button", { type: "button", class: "check-row fx-complete", role: "checkbox", "aria-checked": String(r.checked),
    onclick: () => factsCall("PUT", "/api/facts-relatives", { checked: !r.checked }) },
    h("span", { class: "check" + (r.checked ? " on" : "") }),
    h("span", null, t("This list is complete"),
      h("span", { class: "hint muted" }, t("Every company not listed is answered “No”. Until then, a site that asks is left for you to answer."))));
  return card(t("Relatives at companies"), t("for questions such as “Do you have relatives working at this company?”"), [
    rows.length ? h("div", { class: "fx-rels" }, rows) : h("p", { class: "muted card-p" }, t("No companies listed.")),
    done,
  ], { cls: "fx-card", actions: !FX.newRel && h("button", { type: "button", class: "btn icon sm ghost", id: "fx-add-relative",
    "aria-label": t("Add a company"), title: t("Add a company"), onclick: () => { FX.newRel = { company: "", company_name: "", relation: "", name: "", position: "" }; repaintFacts(); } }, icon("plus")) });
}

// the resume workspace's page (its outline's "Applicant information")
function detailsForm() {
  if (!FX.data) {
    if (FX.error) return [h("div", { class: "ed-head" }, h("h1", null, t("Applicant information"))), loadFailed(FX.error, loadFacts)];
    loadFacts();
    return h("div", { class: "muted" }, t("Loading…"));
  }
  if (FX.stale) loadFacts();
  const cards = FX.data.groups.map((g) => {
    const list = FX.data.fields.filter((f) => f.group === g.id);
    if (!list.length && g.id === "other" && FX.adding !== g.id) return null;
    return card(t(g.name), null, [
      list.length ? h("div", { class: "grid2 fx-grid" }, list.map(factField)) : FX.adding !== g.id && h("p", { class: "muted card-p" }, t("No fields yet.")),
      FX.adding === g.id && h("div", { class: "fx-acts" }, addFactRow(g.id)),
    ], { cls: "fx-card", count: list.length || null,
      actions: h("button", { type: "button", class: "btn icon sm ghost fx-add", "data-group": g.id, "aria-label": t("Add a field to “{group}”", { group: t(g.name) }),
        title: t("Add a field"), onclick: () => { FX.adding = g.id; FX.justOpened = true; repaintFacts(); } }, icon("plus")) });
  });
  return [
    h("div", { class: "ed-head" }, h("h1", null, t("Applicant information"))),
    h("p", { class: "muted fx-lead" }, t("Information about you that careers sites ask beyond the resume. Each item is answered once and filled in on every site; which item answers each field of a site is shown on that site's page under Applying.")),
    cards, relativesCard(),
  ];
}

// a company's own answers, on its page: the fields answered per company
function companyFactsCard(c) {
  if (!FX.data) return null;
  const list = FX.data.fields.filter((f) => f.per_company);
  if (!list.length) return null;
  const mine = FX.data.by_company[c.id] || {};
  return card(t("Application answers for this company"), t("the fields answered on each company's page"), [
    h("div", { class: "grid2 fx-grid" }, list.map((f) => h("div", { class: "field fx-field", "data-fact": f.id },
      h("label", { for: "fact-" + f.id + "-co" }, h("span", { class: "fx-name" }, factName(f)), unsavedMark(notSaved(c.id + "|" + f.id))),
      factControl(f, mine[f.id] || "", c.id)))),
  ], { cls: "fx-card", fold: "company-facts" });
}

// where the personal information is, from anywhere
// the applicant information page; `fid`: with that item's box ready to type in
async function openPersonalInfo(fid) {
  setWorkspace("resume");
  await select("details");
  const el = typeof fid === "string" && document.querySelector(`#editor [data-fact="${CSS.escape(fid)}"]`);
  if (!el) return;
  el.scrollIntoView({ block: "center" });
  const box = el.querySelector("input, .select");
  if (box) box.focus({ preventScroll: true });
}
