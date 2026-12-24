// Autofill workspace (Ctrl+3): a local copy of each online profile (the sites the user lists:
// LinkedIn, BOSS直聘, any other), kept in sync with the site like a working copy with its remote.
// Resume Studio drives its own browser (core/browser.py, no extension). The first time, Claude reads the
// profile there and records a read route; after that "Check for updates" reads the site by that route,
// without Claude: changes made on the site come into the copy, the user's own edits here wait to go up,
// and a field changed on both sides is a conflict to settle. Pushing is Claude's, one ticked change at a
// time, each reported back (autofill/api.py). Nothing changes on a site before "Make these changes".
// Loaded after jobs.js and before app.js: only definitions.
"use strict";

const F = {
  sites: null,           // GET /api/autofill: [{id, name, synced_at, signed_out, changes, conflicts}]
  browser: null,         // the browser's status
  site: "linkedin",
  view: {},              // site id -> GET /api/autofill/<site>
  tab: "copy",           // "copy" (the local copy) | "push" (the changes waiting to go up)
  open: {},              // item id -> expanded (or collapsed) by the user
  unfolded: new Set(),   // diffs the user unfolded
  loading: null,
  edits: Promise.resolve(),   // the copy's edits go to the server one after another
  drafts: new Map(),     // field -> what is typed in it, until the server has it ({bad}: refused; it stays, marked, and goes again)
  touched: new Set(),    // fields typed in since the page was drawn: what changed is said once they are left
  ticks: {},             // site id -> ticks on their way to the server: shown at once
  starting: {},          // site id -> the work just asked for there ("check", "learn", "apply"), until the server says how it goes
  error: "", failed: {}, // the list, or a site's view, that could not be loaded: why
};

const OPS = { add: "New", update: "Change", remove: "Remove" };
const APPLIED = { doing: "Working on it…", done: "Done", failed: "Didn't work", skipped: "Skipped" };
const SECTION_NAMES = { basics: "Headline and about", experience: "Experience", education: "Education", projects: "Projects",
  awards: "Honours and awards", skills: "Skills", form: "Personal information", attachment: "Resume file" };
const ADD_ONE = { experience: "Add a position", education: "Add a school", projects: "Add a project", awards: "Add an award" };
const FIELD_NAMES = {
  headline: "Headline", about: "About", title: "Title", org: "Organisation", location: "Location", start: "Start", end: "End",
  description: "Description", degree: "Degree", name: "Project name", role: "Your role", link: "Link", issuer: "Issued by",
  date: "Date", skills: "Skills",
};
const LONG_FIELDS = new Set(["description", "about"]);
const DATE_FIELDS = new Set(["start", "end", "date"]);
const fieldName = (section, name) => {
  if (name === "org") return t(section === "education" ? "School" : "Company");
  if (name === "about" && fillSite().preset === "boss") return t("Personal strengths (个人优势)");
  return t(FIELD_NAMES[name] || name);
};
const fillView = () => F.view[F.site] || null;
// what the browser shows, in a few words ("" for an empty tab)
const pageName = (b) => (b && b.url && b.url !== "about:blank" ? b.title || b.url.replace(/^https?:\/\/(www\.)?/, "") : "");
const SITE_NAMES = { linkedin: "LinkedIn", boss: "BOSS直聘" };   // before the list has loaded
const fillSite = () => ((F.sites || []).find((s) => s.id === F.site)) || { id: F.site, name: SITE_NAMES[F.site] || F.site };
// the Platforms (LinkedIn, BOSS直聘…); a company's 网申 profile (kind "company") is on the company's page instead
const platformSites = () => (F.sites || []).filter((s) => s.kind !== "company");
const companySite = (cid) => (F.sites || []).find((s) => s.kind === "company" && s.company === cid) || null;
// an item in a few words, the way autofill/profile.py label_of says it
const LABEL_PARTS = { experience: ["title", "org"], education: ["degree", "org"], projects: ["name", "role"], awards: ["title", "issuer"] };
const itemTitle = (section, fields) => (LABEL_PARTS[section] || []).map((k) => (fields || {})[k]).filter(Boolean).join(" · ") || t("(untitled)");

// ================================================================ data
// the browser's state, as the newest answer gives it: every change is numbered (core/browser.py status()["seq"]), and an
// answer built before a change that came in already (a site's view on its way while the browser started) never draws
// the older state over it. The chip said "not started" while the browser ran (CI, 2026-12-02).
function takeBrowser(b) {
  if (!b) return F.browser;
  if (F.browser && b.seq != null && F.browser.seq != null && b.seq < F.browser.seq) return F.browser;
  F.browser = b;
  return b;
}

async function loadFill() {
  if (F.loading) return F.loading;
  F.loading = (async () => {
    try {
      const r = await api("GET", "/api/autofill");
      // loaded each time Applying is opened: the tables are drawn again only when the sites are new or changed
      const same = F.sites && JSON.stringify(F.sites) === JSON.stringify(r.sites);
      F.sites = r.sites; F.presets = r.presets; F.error = ""; takeBrowser(r.browser);
      if (!F.sites.length) { if (!same) paintFill(); renderWsTools(); return; }
      if (!F.sites.some((s) => s.id === F.site)) F.site = (platformSites()[0] || F.sites[0]).id;
      await loadFillSite(F.site);
      // the sites are new to the tables (the platforms table, the companies' application-profile column)
      // and the bar's chip either way: it names a site by the list ("BOSS直聘", not zhipin.com)
      if (W.ws === "fill" && !same) paintFill();
      if (W.ws === "fill") renderWsTools();
    } catch (e) {
      F.error = e.message;
      if (F.sites) toast(e.message); else if (W.ws === "fill") paintFill();   // nothing to show yet: the page itself says so
    }
    finally { F.loading = null; }
  })();
  return F.loading;
}

// a site's view from the server, kept only if no request started after it has answered already: an edit's answer
// that came after the reload a site reading set off drew the tabs from before the conflict (0 beside a conflict
// on screen, 2026-11-10). One that comes too late is dropped and the site read again, so nothing is lost.
let viewAsked = 0;
const viewTaken = {};   // site id -> number of the newest request whose answer is shown
async function takeView(site, call) {
  const n = ++viewAsked;
  const v = await call();
  if (n < (viewTaken[site] || 0)) { setTimeout(() => loadFillSite(site, { quiet: true })); return null; }
  viewTaken[site] = n;
  F.view[site] = v;
  delete F.failed[site];
  layTicks(site);   // an answer from before the last tick doesn't take it back
  return v;
}

async function loadFillSite(id = F.site, { quiet = false } = {}) {
  if (id === F.gone) return;   // being removed from the list
  try {
    const v = await takeView(id, () => api("GET", "/api/autofill/" + encodeURIComponent(id)));
    if (!v) return;
    takeBrowser(v.browser);
  } catch (e) {
    if (F.view[id]) { if (!quiet) toast(e.message); return; }
    F.failed[id] = e.message;   // nothing to show yet: the page itself says so
    if (id === F.site && W.ws === "fill") paintFill();
    return;
  }
  if (id !== F.site) return;   // the user went on to another site meanwhile
  if (W.ws !== "fill") return;
  // only a page that shows the site's view is drawn again (a platform's page, a company's 网申资料); on a table only
  // the bar's browser chip. Every view that came in redrew the table: 5,000 companies, drawn anew for nothing, and
  // the table kept for going back was dropped (CI, 2026-12-02)
  if (H.page && (H.page.kind === "platform" || H.page.kind === "company")) whenReleased(repaintCopy);
  renderWsTools();
}


// one edit to the local copy (autofill/service.py `edit`); edits go one after another, in order. `draft`: the typing it saves
function editCopy(op, { repaint = true, draft = null } = {}) {
  const site = draft ? draft.site : F.site;
  // the other side taken, an undo, an entry removed: typing there that was refused goes with it
  if (!draft) for (const d of [...F.drafts.values()]) {
    const { item, field } = d.op;
    if (d.site === site && (op.op === "remove" ? op.item === item : [`${item}.${field}`, "item." + item, item].includes(op.key || op.change))) { clearTimeout(d.timer); F.drafts.delete(d.key); }
  }
  const run = async () => {
    let done = null;   // the server's answer: the edit is made, even when a newer view is on screen already
    try {
      const v = await takeView(site, async () => (done = await api("PUT", `/api/autofill/${encodeURIComponent(site)}/local`, op)));
      if (draft && F.drafts.get(draft.key) === draft) F.drafts.delete(draft.key);
      if (!v || site !== F.site || W.ws !== "fill") return done;
      // typing redraws only the tabs and the foot; an answer that brings or settles a conflict redraws the copy too,
      // or its fields and its tab disagreed (a conflict on a field, none on the tab: CI, 2026-12-02)
      const shown = Number(($("#fill-tabs .fs-n.warn") || {}).textContent || 0);   // the conflicts last drawn
      if (repaint || shown !== Object.keys(v.conflicts || {}).length) whenReleased(repaintCopy); else { paintFillFoot(); paintFillTabs(); }
      return done;
    } catch (e) {
      toast(e.message, { warn: !!draft });
      if (draft) { draft.going = false; draft.bad = true; whenReleased(repaintCopy); }
      return null;
    }
  };
  F.edits = F.edits.then(run, run);
  return F.edits;
}
const repaintCopy = () => { if (W.ws === "fill") paintFill(); };

// typing in a field: saved a moment after the last key. What is typed is kept beside the page until the server has it,
// so a page drawn anew meanwhile shows it, and a save that was refused loses nothing
const fieldDraft = (item, field) => F.drafts.get(`${F.site}|${item}|${field}`);
function draftSet(item, field, value) {
  const key = `${F.site}|${item}|${field}`, was = F.drafts.get(key);
  if (was) clearTimeout(was.timer);
  const d = { key, site: F.site, op: { op: "set", item, field, value }, value, bad: !!(was && was.bad), going: false, timer: 0 };
  F.drafts.set(key, d);
  return d;
}
function typed(item, field, value) {
  const d = draftSet(item, field, value);
  F.touched.add(d.key);
  d.timer = setTimeout(() => sendDraft(d), 450);
}
function sendDraft(d, repaint = d.bad) {
  clearTimeout(d.timer);
  if (d.going) return F.edits;
  d.going = true;
  return editCopy(d.op, { repaint, draft: d });
}
// a value picked rather than typed (a date)
const setField = (item, field, value) => sendDraft(draftSet(item, field, value), true);
// a field left: saved at once, and the page says what changed (the frame, "now on the site", the entry's name)
function leftField(item, field) {
  if (repainting) return;
  const key = `${F.site}|${item}|${field}`, d = F.drafts.get(key);
  if (!d && !F.touched.has(key)) return;
  F.touched.delete(key);
  if (d && !d.going) { sendDraft(d, true); return; }
  F.edits.then(() => whenReleased(repaintCopy));
}
// everything typed is on its way before the page moves on; false: some of it was not saved
async function flushTyping() {
  for (const d of [...F.drafts.values()]) sendDraft(d);
  await F.edits;
  return ![...F.drafts.values()].some((d) => d.site === F.site);
}
// the window is closed or reloaded: the last words typed still go (a request that outlives the page)
function lastSave(url, body) {
  fetch(url, { method: "PUT", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).catch(() => {});
}
window.addEventListener("pagehide", () => {
  for (const d of F.drafts.values()) lastSave(`/api/autofill/${encodeURIComponent(d.site)}/local`, d.op);
  if (document.activeElement && document.activeElement.saveNow) document.activeElement.saveNow();
});

// the ticks: shown at once, sent one after another. Each save holds every tick, so two quick ones sent side by side
// undid each other
function layTicks(site) {
  const v = F.view[site], now = F.ticks[site];
  if (v && now) for (const p of v.pending) if (p.id in now.ticks) p.checked = now.ticks[p.id];
}
function saveTicks(change) {
  const site = F.site, v = fillView();
  const had = Object.fromEntries(v.pending.map((p) => [p.id, p.checked]));
  const now = F.ticks[site] || (F.ticks[site] = { saved: had, waiting: 0 });
  const ticks = now.ticks = { ...had, ...change };
  now.waiting++;
  layTicks(site);
  paintFill();
  const run = async () => {
    try {
      await takeView(site, () => api("PUT", "/api/autofill/" + encodeURIComponent(site), { ticks }));
      now.saved = ticks;
    } catch (e) { toast(e.message); if (now.ticks === ticks) { now.ticks = now.saved; layTicks(site); } }
    if (!--now.waiting) delete F.ticks[site];
    if (site === F.site) whenReleased(repaintCopy);
  };
  F.edits = F.edits.then(run, run);
  return F.edits;
}

async function chooseTarget(fields) {
  const site = F.site;
  try { await takeView(site, () => api("PUT", "/api/autofill/" + encodeURIComponent(site), fields)); }
  catch (e) { toast(e.message); }
  paintFill();
}

// a chat the server started for this workspace: show it on the left
async function fillChat(url, body = {}) {
  if (!ui.chat.available) { toast(missingAgentText()); return null; }
  let r;
  try { r = await api("POST", url, { ...chatSettings(), ...body }); }
  catch (e) { toast(e.message); return null; }
  if (!r.chat) return r;   // the recorded recipes go first; the AI's chat starts after them
  ui.chat.list = [r.chat, ...ui.chat.list.filter((c) => c.id !== r.chat.id)];
  await openChat(r.chat.id);
  return r;
}

async function openSite() {
  try {
    const r = await api("POST", `/api/autofill/${F.site}/open`, {});
    takeBrowser(r.browser);
    paintSignin();
    if (r.signed_out) toast(t("Sign in to {site} in the browser window; Resume Studio's browser keeps you signed in.", { site: fillSite().name }), { ms: 7000 });
  } catch (e) { toast(e.message, { ms: 7000 }); }
  loadFillSite();
}

async function showBrowser() {
  if (!(await closePlainFirst(t("Close and show the browser")))) return;
  try { takeBrowser(await api("POST", "/api/browser/start", {})); }
  catch (e) { toast(e.message, { ms: 7000 }); }
  paintFill(); renderWsTools();
}


// one piece of work started at a time on a site: the browser takes seconds to start, and a second press meanwhile
// started the same work twice. Its button spins from the press until the server says how it goes
async function startWork(what, run) {
  const site = F.site;
  if (F.starting[site]) return;
  F.starting[site] = what;
  repaintCopy();
  try { await run(); }
  finally { delete F.starting[site]; if (site === F.site) repaintCopy(); }
}

function checkSite() {
  return startWork("check", async () => {
    await flushTyping();
    const v = fillView();
    if (v && !v.route.recorded && !ui.chat.available) { toast(missingAgentText()); return; }
    if (!(await closePlainFirst(t("Close and check for updates")))) return;
    if (v && v.route.recorded) {
      try { await api("POST", `/api/autofill/${encodeURIComponent(F.site)}/check`, {}); }
      catch (e) { toast(e.message, { ms: 7000 }); }
      await loadFillSite();
      return;
    }
    const r = await fillChat(`/api/autofill/${F.site}/check`);
    if (r) await loadFillSite();
  });
}

function learnRoute() {
  return startWork("learn", async () => {
    await flushTyping();
    if (!(await closePlainFirst(t("Close and record the route")))) return;
    const r = await fillChat(`/api/autofill/${F.site}/learn`);
    if (r) await loadFillSite();
  });
}

// what is typed but not saved would go up as it was before: said, never pushed over
async function savedBeforePush() {
  if (await flushTyping()) return true;
  toast(t("Nothing was pushed: some text in the copy is not saved yet. It is marked “Not saved”."), { ms: 7000, warn: true });
  return false;
}

function applyPlan() {
  return startWork("apply", async () => {
    if (!(await savedBeforePush())) return;
    const v = fillView();
    if (!v || !v.pending.some((p) => p.checked)) return;
    if (!(await closePlainFirst(t("Close and make the changes")))) return;
    // changes with a recorded recipe go up without AI; a chat opens only for the ones the AI makes
    if (!v.pending.some((p) => p.checked && p.via !== "recipe")) {
      try { await api("POST", `/api/autofill/${encodeURIComponent(F.site)}/apply`, {}); }
      catch (e) { toast(e.message, { ms: 7000 }); }
      await loadFillSite();
      return;
    }
    const r = await fillChat(`/api/autofill/${F.site}/apply`);
    if (r) await loadFillSite();
  });
}

// a change whose recipe stopped: the AI makes it, and records the recipe anew on the way
function redoByAI(i) {
  return startWork("apply", async () => {
    if (!(await savedBeforePush())) return;
    if (!(await closePlainFirst(t("Close and make the changes")))) return;
    const r = await fillChat(`/api/autofill/${F.site}/apply`, { only: [i.id], ai: true });
    if (r) await loadFillSite();
  });
}

function listenFill(es) {
  es.addEventListener("autofill", (m) => {
    const d = JSON.parse(m.data || "{}");
    if (!F.sites) return;
    const had = F.sites.map((s) => s.id).join();
    if (F.sites.length && F.site !== F.gone && (!d.site || d.site === F.site)) loadFillSite(F.site, { quiet: true });
    api("GET", "/api/autofill").then((r) => {
      F.sites = r.sites; F.presets = r.presets;
      // the list itself changed (here or in another window): the page follows it
      if (had !== F.sites.map((s) => s.id).join() || !F.sites.some((s) => s.id === F.site)) fillSitesChanged();
      else if (W.ws === "fill" && H.tab === "platforms" && !H.page) paintHunt();   // the table: a logo found, a check done
      else if (W.ws === "fill") paintFillSites();
    }).catch(() => {});
  });
  es.addEventListener("browser", (m) => {
    const was = F.browser;
    takeBrowser(JSON.parse(m.data || "{}"));
    // a browser work started closes itself when the work is done; a few seconds before, the user may keep it
    if (F.browser.closing && F.browser.shown && !(was && was.closing)) {
      toast(t("Resume Studio's browser closes in a few seconds: the work in it is done."),
        { ms: 14000, action: { label: t("Keep it open"), fn: () => api("POST", "/api/browser/keep", {}).catch((e) => toast(e.message)) } });
    }
    paintSignin();
    if (W.ws === "fill") { paintFillBrowser(); renderWsTools(); }
  });
  api("GET", "/api/browser").then((b) => { if (!F.browser) F.browser = b; paintSignin(); }).catch(() => {});
}

// ================================================================ sign-in mode
// Some sites won't sign in a browser that is being driven (their risk checks see it and drop the request).
// Sign-in mode reopens Resume Studio's browser profile as a plain browser; the bar stays up, in every
// workspace, until the user switches back.
async function signInMode(url) {
  if (!/^https?:\/\//.test(url || "")) return;
  try { takeBrowser(await api("POST", "/api/browser/sign-in", { url })); }
  catch (e) { toast(e.message, { ms: 7000 }); }
  paintSignin();
  if (W.ws === "fill") { paintFillBrowser(); renderWsTools(); }
}

async function signedIn(btn) {
  if (btn) btn.disabled = true;
  try { takeBrowser(await api("POST", "/api/browser/sign-in/done", {})); }
  catch (e) { toast(e.message, { ms: 7000 }); if (btn) btn.disabled = false; }
  paintSignin();
  if (W.ws === "fill") { paintFillBrowser(); renderWsTools(); }
}

// The site a plain window is open on, by name ("BOSS直聘", not "zhipin.com"): the site whose address it is, else
// the address's host
function plainSiteName(b) {
  let host = "";
  try { host = new URL((b || {}).signin_url || "").hostname.replace(/^www\./, ""); } catch (e) { return (b || {}).signin_url || ""; }
  const site = (F.sites || []).find((s) => {
    try { const own = new URL(s.home).hostname.replace(/^www\./, ""); return host === own || host.endsWith("." + own) || own.endsWith("." + host); }
    catch (e) { return false; }
  });
  return site ? site.name : host;
}
const plainBrowseOpen = () => (F.browser || {}).state === "signin" && F.browser.signin_purpose === "browse";

// Work on the browser (check for updates, push, show Resume Studio's browser) needs the profile the plain window has
// open, so that window closes first. It is the user's window, maybe with something typed and not saved, so they say
// so first; false when they keep it.
async function closePlainFirst(ok) {
  if (!plainBrowseOpen()) return true;
  const site = plainSiteName(F.browser);
  return confirmOver(t("Close the {site} window?", { site }),
    t("Resume Studio's browser uses the same profile as the separate {site} window, so that window closes first. Anything typed in it and not yet saved will be lost.", { site }),
    ok);
}

// the chip, while a plain window is open: switch to it (never close it)
async function frontPlain() {
  try { takeBrowser(await api("POST", "/api/browser/plain/front", {})); }
  catch (e) { toast(e.message, { ms: 7000 }); }
  paintSignin();
  if (W.ws === "fill") { paintFillBrowser(); renderWsTools(); }
}

function paintSignin() {
  const el = $("#signin-bar");
  if (!el) return;
  const b = F.browser || {};
  // a site looked around in has no bar: the browser chip says where it is, and switches to it or closes it (a bar
  // across every workspace was for something the user has to act on, which only a sign-in is)
  if (b.state !== "signin" || b.signin_purpose === "browse") { el.replaceChildren(); el.classList.add("hidden"); return; }
  const where = plainSiteName(b);
  el.classList.remove("hidden");
  el.replaceChildren(icon("user"),
    h("span", { class: "nb-text" }, t("Sign in to {site} in the browser window that just opened. Resume Studio isn't controlling it, so the site sees an ordinary browser.", { site: where })),
    h("span", { class: "spacer" }),
    h("button", { class: "btn sm primary", id: "signin-done", onclick: (e) => signedIn(e.currentTarget) }, icon("check"), t("I've signed in: switch back")));
}

// the resume changed: what it suggests for each copy did too
let fillResumeTimer = 0;
function fillAfterResumeChange() {
  clearTimeout(fillResumeTimer);
  fillResumeTimer = setTimeout(() => { if (F.sites && F.sites.length) loadFillSite(F.site, { quiet: true }); }, 1200);
}

// ================================================================ a platform's page (hunt.js's Platforms tab opens it)
function paintPlatform() {
  const el = $("#fillspace");
  if (!el) return;
  // a company's 网申 profile goes back to its company; a platform's to the Platforms
  const own = fillSite().kind === "company" ? fillSite().company : null;
  // back to where it was opened from: its company's page, or the Job sites table
  const back = own && H.tab === "companies" ? backToCompany(own, t("Application profile")) : backTo("platforms", fillSite().name);
  if (!F.sites || !fillView()) {
    const why = F.sites ? F.failed[F.site] : F.error;
    el.replaceChildren(huntBar(), h("div", { class: "fill-wrap" }, back,
      why ? loadFailed(why, () => (F.sites ? loadFillSite() : loadFill())) : h("div", { class: "muted" }, t("Loading…"))));
    return;
  }
  const wrap = el.querySelector(".fill-scroll");
  const scroll = wrap ? wrap.scrollTop : 0;
  const v = fillView();
  el.replaceChildren(
    huntBar(),
    h("div", { class: "fill-scroll" },
      h("div", { class: "fill-wrap" },
        back,
        h("div", { class: "fill-head" },
          own ? h("div", { class: "fh-text" }, h("h1", null, t("Your profile on {company}'s careers site", { company: fillSite().name })),
            h("p", null, t("The online resume {company} reads with every application on its site. Resume Studio keeps a copy, compared with the subset its company's page says.", { company: fillSite().name })),
            fillSite().learned_from && h("p", { class: "muted" }, t("Its sections and limits come from {site}, on the same recruiting system ({system}); the AI checks them on its first read.",
              { site: ((F.sites || []).find((s) => s.id === fillSite().learned_from) || {}).name || fillSite().learned_from, system: fillSite().system })))
            : h("div", { class: "fh-text" }, h("h1", null, t("Your profile on {site}", { site: fillSite().name })),
              h("p", null, t("Resume Studio keeps a copy of each profile. Edit it here or on the site: “Check for updates” brings the site's changes in, and yours go up when you say so."))),
          // the site's own actions: open it, ⋯
          h("div", { id: "fill-sites", class: "fill-sites" })),
        h("div", { id: "fill-browser" }),
        syncCard(v),
        v.synced && h("div", { id: "fill-tabs" }),
        v.synced && (F.tab === "push" ? pushArea(v) : copyArea(v)))),
    h("div", { id: "fill-foot", class: "fill-foot" }));
  paintFillSites();
  paintFillBrowser();
  paintFillTabs();
  paintFillFoot();
  const nw = el.querySelector(".fill-scroll");
  if (nw) nw.scrollTop = scroll;
  for (const ta of el.querySelectorAll("textarea")) autosizeFull(ta);
}

// ---- the sync state: never read / reading / when, what came in, the route
function syncCard(v) {
  const site = fillSite();
  const reading = !!v.reading;
  const starting = F.starting[site.id];
  if (!v.synced) {
    const err = (v.last_check || {}).error;
    return h("div", { class: "fill-card fill-start" },
      h("h2", null, t("Read your {site} profile once", { site: site.name })),
      // a read that was tried and didn't finish says so, not only "read it once". Only in the window's own words:
      // the recorded error is the AI's (often English, sometimes an instruction to it), never shown here
      err && !v.signed_out && h("div", { class: "fill-banner warn" }, icon("alert"), h("span", { class: "nb-text" },
        (v.last_check || {}).signed_out ? t("{site} wants you to sign in.", { site: site.name }) : t("The last read of {site} didn't finish. Read it again below.", { site: site.name }))),
      h("ol", { class: "fill-steps" },
        h("li", null, t("Sign in to {site} once in Resume Studio's browser (“Open {site}” above).", { site: site.name })),
        h("li", null, t("The AI reads your profile there and records how to read it: which pages, and where each field is.")),
        h("li", null, t("From then on “Check for updates” reads {site} by itself in seconds, without AI, and you edit the copy here.", { site: site.name }))),
      h("p", { class: "muted" }, t("Nothing changes on {site} until you press “Make these changes”.", { site: site.name })),
      h("div", { class: "row" },
        h("button", { class: "btn primary", id: "fill-check", "aria-busy": (reading || starting) && "true", disabled: !ui.chat.available || reading || !!starting,
          title: ui.chat.available ? null : missingAgentText(), onclick: checkSite }, icon("sparkle"),
          reading ? t("The AI is reading") : t("Read {site}", { site: site.name }))));
  }
  const c = v.checking;
  const lc = v.last_check || {};
  const r = v.route;
  // while it reads, "Check for updates" spins and says how far it got: one spinner for one piece of work
  const going = !!c || reading || starting === "check" || starting === "learn";
  const busyText = c ? (c.pages ? t("Reading {site}: page {n} of {total}", { site: site.name, n: Math.max(1, c.page), total: c.pages }) : t("Reading {site}", { site: site.name }))
    : reading ? t("The AI is reading") : going ? t("Reading {site}", { site: site.name }) : null;
  const status = busyText ? null
    : lc.error ? h("span", { class: "fs-status bad" }, icon("alert"), lc.signed_out ? t("{site} wants you to sign in.", { site: site.name }) : t("The last check didn't finish."))
    : h("span", { class: "fs-status" }, icon("check"),
      (lc.mode === "claude" || !lc.at) && !lc.synced ? t("The AI read {site}", { site: site.name })   // no check yet: the copy is Claude's first read
        : lc.synced ? t("{n} change from {site} came into the copy", { n: lc.synced, site: site.name }, "{n} changes from {site} came into the copy")
        : t("Nothing new on {site}", { site: site.name }));
  // the site's other actions (read anew, settings, open it) are in the page head's ⋯, once
  const broken = r.broken && !c && !reading;
  // a read that failed with no way to tell whether the user is still signed in (no sign-in check recorded, no sign
  // on the page): an expired sign-in is far likelier than a redesign (国聘 signs people out often), so signing in and
  // checking again comes first, and recording the route anew second
  // (a failure recorded before this knew of sign-ins has no "sign_in": unsure too)
  const unsure = broken && lc.sign_in !== "in";
  return h("div", { class: "fill-card fill-sync" },
    h("div", { class: "fsy-row" },
      h("div", { class: "fsy-text" },
        h("b", null, t("Your copy of {site}", { site: site.name })),
        h("span", { class: "muted" }, v.synced_at ? t("synced {when}", { when: relTime(v.synced_at) }) : "")),
      // a broken route is said once, by the banner below with its reason: not also as "the last check didn't finish"
      !broken && !v.signed_out && status,
      h("span", { class: "spacer" }),
      // a broken route can't check: the row's button is the way on, never one that fails the same way again
      broken && !unsure
        ? h("button", { class: "btn primary", id: "fill-check", "aria-busy": going && "true", disabled: !ui.chat.available || !!starting, title: ui.chat.available ? null : missingAgentText(), onclick: learnRoute },
          icon("sparkle"), t("Record the route anew"))
        : h("button", { class: "btn", id: "fill-check", "aria-busy": going && "true", disabled: going || !!starting || (!r.recorded && !ui.chat.available),
          title: !r.recorded && !ui.chat.available ? missingAgentText() : null, onclick: checkSite },
          icon("refresh"), busyText || t("Check for updates"))),
    !broken && h("div", { class: "fsy-route muted" }, r.recorded
      ? t("Reads {site} by the recorded route ({n} page), without AI.", { site: site.name, n: r.pages }, "Reads {site} by the recorded route ({n} pages), without AI.")
      : t("No read route yet: “Check for updates” lets the AI read {site} and record one.", { site: site.name })),
    r.broken && !unsure && h("div", { class: "fill-banner warn" }, icon("alert"),
      h("span", { class: "nb-text" }, t("The route no longer reads {site}. {site} still has you signed in, so the site has probably changed; the AI can read it again and record the route anew.", { site: site.name }))),
    unsure && h("div", { class: "fill-banner warn", id: "fill-unsure" }, icon("alert"),
      h("span", { class: "nb-text" }, t("Resume Studio couldn't read {site}. The sign-in may have expired, or the site may have changed. Sign in to {site}, then check for updates again; if it still can't be read, have the AI record the route anew.", { site: site.name })),
      h("button", { class: "btn sm primary", onclick: openSite }, icon("external"), t("Sign in to {site}", { site: site.name })),
      h("button", { class: "btn sm", "aria-busy": starting === "learn" && "true", disabled: !ui.chat.available || !!starting, title: ui.chat.available ? null : missingAgentText(), onclick: learnRoute },
        icon("sparkle"), t("Record the route anew"))),
    (lc.notes || []).map((n) => h("div", { class: "fill-banner" }, icon("alert"), h("span", { class: "nb-text" },
      n.kind === "removed_there_changed_here"
        ? t("“{item}” is gone from {site}, but you had edited it here: it stays in your copy and goes up again if you push it.", { item: n.label, site: site.name })
        : t("“{item}” changed on {site}, but you had removed it here: it stays removed in your copy.", { item: n.label, site: site.name })))));
}

function paintFillTabs() {
  const box = $("#fill-tabs");
  const v = fillView();
  if (!box || !v) return;
  const n = v.pending.length;
  const nc = Object.keys(v.conflicts).length;
  box.replaceChildren(h("div", { class: "fill-viewtabs", role: "tablist" },
    h("button", { type: "button", role: "tab", class: "fv-tab" + (F.tab === "copy" ? " on" : ""), "aria-selected": String(F.tab === "copy"),
      onclick: () => setFillTab("copy") }, t("The copy"), nc ? h("span", { class: "fs-n warn" }, nc) : null),
    h("button", { type: "button", role: "tab", class: "fv-tab" + (F.tab === "push" ? " on" : ""), "aria-selected": String(F.tab === "push"),
      id: "fill-tab-push", onclick: () => setFillTab("push") }, t("To push"), n ? h("span", { class: "fs-n" }, n) : null)));
}

async function setFillTab(tab) {
  if (tab === F.tab) return;
  await flushTyping();
  F.tab = tab;
  store("fill-tab", tab);
  paintFill();
}

// ================================================================ the copy (editable)
function copyArea(v) {
  const site = fillSite();
  const local = v.local || { basics: {}, items: [], skills: [] };
  const base = v.base || { basics: {}, items: [], skills: [] };
  const busy = new Set(v.applying || []);
  const baseById = Object.fromEntries((base.items || []).map((i) => [i.id, i]));
  const ref = v.reference || { items: {}, basics: {}, missing: [], skills: [] };
  const sections = [...(v.site.basics.length ? ["basics"] : []), ...v.site.sections];
  const nc = Object.keys(v.conflicts).length;
  const out = [compareCard(v)];
  if (nc) out.push(h("div", { class: "fill-banner warn" }, icon("alert"), h("span", { class: "nb-text" },
    t("{n} field was changed both here and on {site}: pick which to keep below. Pushing waits until then.", { n: nc, site: site.name },
      "{n} fields were changed both here and on {site}: pick which to keep below. Pushing waits until then."))));
  for (const sec of sections) {
    if (sec === "basics") {
      out.push(h("div", { class: "fill-group" }, h("div", { class: "fg-title" }, t(SECTION_NAMES.basics)),
        h("div", { class: "fi copy" }, h("div", { class: "fi-body" },
          v.site.basics.map((name) => fieldEdit(v, { id: "basics", section: "basics", fields: local.basics },
            { fields: base.basics }, name, ref.basics[name], busy.has("basics." + name)))))));
      continue;
    }
    if (sec === "skills") { out.push(skillsCard(v, local, base, ref, busy.has("skills"))); continue; }
    const items = local.items.filter((i) => i.section === sec);
    const removed = base.items.filter((b) => b.section === sec && !local.items.some((l) => l.id === b.id));
    const missing = ref.missing.filter((m) => m.section === sec);
    out.push(h("div", { class: "fill-group" },
      h("div", { class: "fg-title" }, t(SECTION_NAMES[sec] || sec)),
      items.map((it) => copyItem(v, it, baseById[it.id], ref.items[it.id], busy.has("item." + it.id))),
      removed.map((b) => h("div", { class: "fi removed", "data-id": b.id }, h("div", { class: "fi-row" },
        h("span", { class: "fi-op op-remove" }, t("Removed")), h("span", { class: "fi-label" }, h("span", { class: "fi-name" }, itemTitle(b.section, b.fields))),
        h("span", { class: "muted fi-hint" }, t("goes from {site} when you push", { site: site.name })),
        h("button", { class: "btn sm ghost", onclick: () => editCopy({ op: "revert", change: "item." + b.id }) }, icon("rewind"), t("Keep it"))))),
      missing.map((m) => h("div", { class: "fi suggest" }, h("div", { class: "fi-row" },
        h("span", { class: "fi-op op-ref" }, t("In your resume")), h("span", { class: "fi-label" }, h("span", { class: "fi-name" }, m.label)),
        h("span", { class: "muted fi-hint" }, t("not in this copy")),
        h("button", { class: "btn sm", onclick: () => addItem(sec, m.fields) }, icon("plus"), t("Add to the copy"))))),
      ADD_ONE[sec] && h("button", { type: "button", class: "btn sm ghost fill-add", onclick: () => addItem(sec, {}) }, icon("plus"), t(ADD_ONE[sec]))));
  }
  out.push(formGroup(v));
  out.push(skippedGroup(v, ref.skipped || []));
  return h("div", { class: "fill-copy" }, out);
}

// ---- the site's personal-information fields: which of the user's applicant details answers each (recorded once
// per site, by the AI on a read or by the user here; matched by wording until then), and what goes in
function formMatch(label, body) {
  const site = F.site;
  return takeView(site, () => api("PUT", `/api/autofill/${encodeURIComponent(site)}/form-map`, { label, ...body }))
    .then((v) => { if (v && site === F.site && W.ws === "fill") paintFill(); return true; }, (e) => { toast(e.message, { warn: true }); return false; });
}
// an answer for this site only, typed in: refused, it stays as typed, marked, and goes again once the field is left
async function saveOwnAnswer(label, value) {
  const key = `form:${F.site}|${label}`, mine = { v: value, going: true };
  FX.unsaved.set(key, mine);
  const ok = await formMatch(label, { value });
  if (FX.unsaved.get(key) !== mine) return;
  if (ok) FX.unsaved.delete(key); else mine.going = false;
  whenReleased(repaintCopy);
}

// the applicant item a site's field is matched to, by the name the window gives it
function formTargetName(x) {
  const f = FX.data && FX.data.fields.find((y) => y.id === x.to);
  if (f) return factName(f);
  const d = FX.data && FX.data.derived.find((y) => y.id === x.to);
  return d ? t(d.name) : x.field_name;
}

function formRuleText(x) {
  const r = x.rule;
  if (!r) return "";
  x = { ...x, field_name: formTargetName(x) };
  if (r.as) return t("In the site's own wording");
  if (r.op === "filled") return t("Worked out: {yes} when {field} is filled in, otherwise {no}", { field: x.field_name, yes: r.yes, no: r.no });
  return t("Worked out: {yes} when {field} {op} {than}, otherwise {no}", { field: x.field_name, op: { ">=": "≥", "<=": "≤", "!=": "≠" }[r.op] || r.op, than: r.than, yes: r.yes, no: r.no });
}

function formGroup(v) {
  const rows = v.form_fields || [];
  if (!rows.length) return null;
  if (!FX.data) {   // drawn again once the applicant details are in
    if (FX.error) return loadFailed(FX.error, loadFacts);
    loadFacts();
    return null;
  }
  const site = fillSite();
  const options = [
    { value: "", label: t("Match by the field's wording") },
    ...FX.data.derived.map((d) => ({ value: d.id, label: t(d.name), group: t("From the resume") })),
    ...FX.data.groups.flatMap((g) => FX.data.fields.filter((f) => f.group === g.id).map((f) => ({ value: f.id, label: factName(f), group: t(g.name) }))),
    ...(site.kind === "company" ? [{ value: "relatives", label: t("Relatives at the company"), group: t("Other") }] : []),
    { value: "__site", label: t("An answer for this site only"), group: t("Other") },
  ];
  const open = rows.filter((x) => x.state !== "ok").length;
  const row = (x, i) => {
    const pick = uiSelect({ id: "ffm-" + i, label: x.label, value: x.how === "site" ? "__site" : x.how === "set" ? x.to : x.how === "auto" ? x.to : "",
      menuWidth: 300, search: true, searchPlaceholder: t("Search"), placeholder: t("Not matched"), cls: "ffm-pick",
      options: x.how === "none" ? [{ value: "", label: t("Not matched") }, ...options.slice(1)] : options,
      onChange: (val) => (val === "__site" ? formMatch(x.label, { value: "" }) : val ? formMatch(x.label, { to: val }) : formMatch(x.label, { auto: true })) }).el;
    let said;
    if (x.how === "site") {
      const key = `form:${site.id}|${x.label}`, bad = notSaved(key);
      said = [h("input", { type: "text", class: "ffm-own" + (bad ? " unsaved" : ""), value: FX.unsaved.has(key) ? FX.unsaved.get(key).v : x.value, placeholder: t("Not answered"), spellcheck: "false", "aria-label": x.label,
        onchange: (e) => saveOwnAnswer(x.label, e.target.value.trim()),
        onblur: (e) => { if (!repainting && notSaved(key)) saveOwnAnswer(x.label, e.target.value.trim()); } }), bad && h("div", { class: "ff-warn", role: "status" }, t("Not saved"))];
    } else if (x.state === "unanswered") {
      said = h("button", { type: "button", class: "linkish ffm-fill", onclick: () => (x.derived ? select("profile") : openPersonalInfo(x.to)) },
        x.derived ? t("Not in the resume yet") : t("Not answered yet: fill it in"));
    } else if (x.state === "unmatched") {
      said = h("span", { class: "muted" }, t("No answer yet"));
    } else {
      said = h("span", { class: "ffm-val" }, x.sensitive && icon("shield"), x.value);
    }
    const rule = formRuleText(x);
    return h("div", { class: "ffm-row" + (x.state !== "ok" ? " ffm-open" : ""), "data-label": x.label },
      h("div", { class: "ffm-label" }, x.label),
      h("div", { class: "ffm-to" }, pick, rule && h("div", { class: "muted ffm-rule" }, rule)),
      h("div", { class: "ffm-said" }, said));
  };
  return h("div", { class: "fill-group ffm", id: "fill-form" },
    h("div", { class: "fg-title" }, t(SECTION_NAMES.form), open ? h("span", { class: "fs-n warn" }, open) : null),
    h("p", { class: "muted ffm-lead" }, open
      ? t("{n} field of {site} has no answer yet. Match it to an item of your applicant information, or answer it for this site only.",
        { n: open, site: site.name }, "{n} fields of {site} have no answer yet. Match each to an item of your applicant information, or answer it for this site only.")
      : t("Every field is answered from your applicant information, the same way on every push.")),
    h("div", { class: "ffm-head muted" }, h("span", null, t("Field on {site}", { site: site.name })), h("span", null, t("Answered by")), h("span", null, t("Fills in"))),
    rows.map(row));
}

// the resume's entries the site has no section for (拼多多: projects and internships): one quiet row per resume
// section, with what to do if the site does have one. Never a silent gap.
function skippedGroup(v, skipped) {
  if (!skipped.length) return null;
  const site = fillSite();
  const bySec = new Map();
  for (const s of skipped) bySec.set(s.section, [...(bySec.get(s.section) || []), s.label || t("(untitled)")]);
  // 、 between names in Chinese and Japanese (ListFormat's 和 runs into Latin names: "Agentic Coding和Programming")
  const sep = /^(zh|ja)/.test(document.documentElement.lang || "") ? "、" : ", ";
  return h("div", { class: "fill-group fill-skipped", id: "fill-skipped" },
    h("div", { class: "fg-title" }, t("Not on {site}'s profile", { site: site.name })),
    h("p", { class: "muted fsk-note" },
      t("{site}'s online resume has no section for these entries of your resume, so they are not in the copy and are never pushed. If {site} does have such a section, have the AI record the route anew.", { site: site.name }),
      " ", h("button", { type: "button", class: "linkish", disabled: !ui.chat.available || !!F.starting[site.id], title: ui.chat.available ? null : missingAgentText(), onclick: learnRoute },
        t("Record the route anew"))),
    [...bySec].map(([sec, labels]) => h("div", { class: "fi same fsk-row" },
      h("span", { class: "fsk-sec" }, sec),
      h("span", { class: "fsk-names" }, labels.join(sep)))));
}

// an entry taken out of the copy. The site has it: its row says so, with "Keep it". Only the copy had it: Undo puts it back
async function removeItem(it, own) {
  if (!(await editCopy({ op: "remove", item: it.id }))) return;
  whenReleased(() => {
    const row = document.querySelector(`#fillspace .fi.removed[data-id="${CSS.escape(it.id)}"] button`);
    if (row && (!document.activeElement || document.activeElement === document.body)) row.focus({ preventScroll: true });
  });
  if (own) toast(t("“{name}” has been removed", { name: itemTitle(it.section, it.fields) }), { ms: 7000,
    action: { label: t("Undo"), fn: () => addItem(it.section, it.fields) } });
}

async function addItem(section, fields) {
  const r = await editCopy({ op: "add", section, fields });
  if (r && r.item) { F.open[r.item] = true; paintFill(); }
}

// which resume subset and language the copy is compared with (its suggestions)
function compareCard(v) {
  // a company's site gets the subset its company's page says ("Filled from"): picking here changes that one
  const co = v.site.kind === "company" ? v.site.company : null;
  const vs = co ? subsets().filter((x) => x.id !== ALL || v.subset_id === ALL) : subsets();
  const sel = uiSelect({ id: "fill-subset", label: t("Resume subset"), menuWidth: 300, value: v.subset_id,
    options: vs.map((x) => ({ value: x.id, label: subsetName(x), hint: x.id === ALL ? t("every entry") : null })),
    onChange: (id) => co ? editCompany(co, { subset: id }, { repaint: false }).then(() => loadFillSite(F.site, { quiet: true }))
      : chooseTarget({ subset_id: id }) });
  const ls = langs();
  return h("div", { class: "fill-compare" },
    h("span", { class: "muted" }, t("Suggestions from your resume:")), sel.el,
    ls.length > 1 && uiSeg(ls.map((l) => ({ value: l, label: langShort(l), tip: langName(l) })), v.lang, (l) => chooseTarget({ lang: l }),
      { label: t("Resume language") }));
}

function copyItem(v, it, b, ref, busy) {
  const site = fillSite();
  const conflicts = Object.keys(v.conflicts).filter((k) => k.startsWith(it.id + "."));
  const changed = !b || (v.site.fields[it.section] || []).some((f) => String((b.fields || {})[f] || "") !== String(it.fields[f] || ""));
  const open = F.open[it.id] ?? (!b || conflicts.length > 0);
  const tag = !b ? h("span", { class: "fi-op op-add" }, t("New")) : conflicts.length ? h("span", { class: "fi-op op-conflict" }, t("Conflict"))
    : changed ? h("span", { class: "fi-op op-update" }, t("Edited")) : null;
  const sum = [it.fields.start, it.fields.end].filter(Boolean).map((s) => (s === "present" ? t("present") : s)).join(" – ") || it.fields.date || "";
  return h("div", { class: "fi copy" + (open ? " open" : ""), "data-id": it.id },
    h("div", { class: "fi-row" },
      tag,
      h("button", { type: "button", class: "fi-label", "aria-expanded": String(open), onclick: () => { F.open[it.id] = !open; paintFill(); } },
        h("span", { class: "fi-name" }, itemTitle(it.section, it.fields)), sum && h("span", { class: "fi-was" }, sum),
        ref && Object.keys(ref.fields).length > 0 && !open && h("span", { class: "fi-ref-dot", title: t("Your resume words this differently") })),
      busy && h("span", { class: "fi-state s-doing" }, h("span", { class: "spin" }), t(APPLIED.doing)),
      h("button", { type: "button", class: "btn icon sm ghost", title: t("Remove from the copy"), "aria-label": t("Remove from the copy"), disabled: busy,
        onclick: () => removeItem(it, !b) }, icon("trash")),
      h("button", { type: "button", class: "btn icon sm ghost", title: open ? t("Hide the fields") : t("Show the fields"), onclick: () => { F.open[it.id] = !open; paintFill(); } }, icon(open ? "up" : "down"))),
    open && h("div", { class: "fi-body" }, (v.site.fields[it.section] || []).map((f) => fieldEdit(v, it, b, f, ref && ref.fields[f], busy))));
}

// one field of the copy: the text box, what the site has when it differs, a conflict, the resume's wording
function fieldEdit(v, it, b, f, refValue, busy) {
  const site = fillSite();
  const item = it.id;
  const key = `${item}|${f}`;
  const draft = fieldDraft(item, f), bad = !!draft && draft.bad;
  const value = draft ? draft.value : String((it.fields || {})[f] || "");
  const was = b ? String((b.fields || {})[f] || "") : null;
  const conflict = v.conflicts[(item === "basics" ? "basics" : item) + "." + f];
  const lim = v.site.limits[`${it.section}.${f}`];
  const shown = (s) => (DATE_FIELDS.has(f) && s === "present" ? t("present") : s);
  const count = h("span", { class: "ff-count" });
  const over = lim && h("div", { class: "ff-warn" }, t("{site} takes at most {n} characters here: shorten it before it goes up.", { site: site.name, n: lim.toLocaleString() }));
  const paintCount = (s) => {   // while it is typed too, not only once the page is drawn anew
    if (!lim) return;
    count.textContent = `${s.length.toLocaleString()} / ${lim.toLocaleString()}`;
    count.classList.toggle("over", s.length > lim);
    over.classList.toggle("hidden", s.length <= lim);
  };
  paintCount(value);
  const onInput = (e) => {
    paintCount(e.target.value);
    if (e.target.tagName === "TEXTAREA") autosizeFull(e.target);
    typed(item, f, e.target.value);
  };
  const look = { spellcheck: "false", disabled: busy, "aria-label": fieldName(it.section, f), "data-edit": key, oninput: onInput, onblur: () => leftField(item, f) };
  const mark = bad ? " unsaved" : "";
  const box = DATE_FIELDS.has(f) ? dateEdit(it, f, key, value, busy, mark)
    : LONG_FIELDS.has(f) ? h("textarea", { class: "ff-to" + mark, rows: 1, ...look }, value)
      : h("input", { class: "ff-to ff-line" + mark, value, ...look });
  const unread = v.pending.some((p) => p.id === "item." + item && p.fields.some((x) => x.name === f && x.bad_date));
  const differs = was !== null && was !== value && !conflict;
  return h("div", { class: "ff" + (conflict ? " conflict" : differs ? " changed" : "") },
    h("div", { class: "ff-name" }, fieldName(it.section, f), bad && h("span", { class: "ff-unsaved", role: "status" }, t("Not saved")), h("span", { class: "spacer" }),
      differs && h("button", { type: "button", class: "linkish ff-reset", disabled: busy, title: t("Go back to what {site} has", { site: site.name }),
        onclick: () => setField(item, f, was) }, t("Undo my edit")),
      count),
    conflict && h("div", { class: "ff-conflict" },
      h("div", { class: "ffc-head" }, icon("alert"), t("Changed both here and on {site}. Which to keep?", { site: site.name })),
      h("div", { class: "ffc-pair" },
        h("div", { class: "ffc-side" }, h("div", { class: "ffc-k" }, t("Yours")), h("div", { class: "ffc-v" }, shown(conflict.local) || h("i", null, t("(empty)"))),
          h("button", { class: "btn sm", onclick: () => editCopy({ op: "settle", key: (item === "basics" ? "basics" : item) + "." + f, take: "local" }) }, t("Keep my version"))),
        h("div", { class: "ffc-side" }, h("div", { class: "ffc-k" }, t("On {site}", { site: site.name })), h("div", { class: "ffc-v" }, shown(conflict.site) || h("i", null, t("(empty)"))),
          h("button", { class: "btn sm", onclick: () => editCopy({ op: "settle", key: (item === "basics" ? "basics" : item) + "." + f, take: "site" }) }, t("Take {site}'s", { site: site.name }))))),
    box,
    differs && h("div", { class: "ff-from" }, h("span", { class: "ff-k" }, t("Now on {site}:", { site: site.name })), " ", was ? shown(was) : h("i", null, t("(empty)"))),
    refValue && !busy && h("div", { class: "ff-ref" }, h("span", { class: "ff-k" }, t("Your resume:")), " ", h("span", { class: "ffr-v" }, shown(refValue)),
      h("button", { type: "button", class: "linkish", onclick: () => setField(item, f, refValue) }, t("Use this"))),
    unread && h("div", { class: "ff-warn" }, t("This date cannot be read. Pick a month.")),
    over);
}

// a date of the copy: picked, like the resume's months, never typed (2024-13 went up as typed). What the site wrote in
// its own way stays as it is until the user picks another
function dateEdit(it, f, key, value, busy, mark) {
  const label = fieldName(it.section, f), now = isPresent(value);
  const btn = h("button", { type: "button", class: "select month-pick" + mark, "data-date": key, "data-key": key, disabled: busy, "aria-haspopup": "dialog", "aria-label": label },
    icon("calendar"), h("span", { class: "sel-label" + (value && !now ? "" : " ph") }, now ? t("Present") : value ? shortDate(value) : t("Pick a month")), icon("chev"));
  btn.onclick = () => (Float.cur && Float.cur.anchor === btn ? closeFloat()
    : openMonthPicker(btn, label, value, (v) => { if (v !== value) setField(it.id, f, v); }, { yearOnly: true }));
  if (f !== "end") return btn;
  return [btn, h("div", { class: "month-opts" }, h("button", { type: "button", class: "check-row", role: "checkbox", "aria-checked": String(now), "data-key": key + "|present", disabled: busy,
    onclick: () => setField(it.id, f, now ? "" : "present") }, h("span", { class: "check" + (now ? " on" : "") }), t("Present")))];
}

function skillsCard(v, local, base, ref, busy) {
  const site = fillSite();
  const draft = fieldDraft("skills", "skills"), bad = !!draft && draft.bad;
  const value = draft ? draft.value : (local.skills || []).join("\n");
  const ta = h("textarea", { class: "ff-to" + (bad ? " unsaved" : ""), rows: 3, onblur: () => leftField("skills", "skills"), spellcheck: "false", disabled: busy, "aria-label": t("Skills"), "data-edit": "skills|skills",
    oninput: (e) => { autosizeFull(e.target); typed("skills", "skills", e.target.value); } }, value);
  return h("div", { class: "fill-group" }, h("div", { class: "fg-title" }, t(SECTION_NAMES.skills)),
    h("div", { class: "fi copy" }, h("div", { class: "fi-body" },
      h("div", { class: "ff" }, h("div", { class: "ff-name" }, t("One per line"), bad && h("span", { class: "ff-unsaved", role: "status" }, t("Not saved")), h("span", { class: "spacer" }),
        h("span", { class: "ff-count" }, t("{n} skill", { n: (local.skills || []).length }, "{n} skills"))), ta),
      ref.skills.length > 0 && h("div", { class: "ff-ref" }, h("span", { class: "ff-k" }, t("In your resume, not here yet:")), " ",
        h("span", { class: "ffr-v" }, ref.skills.join(", ")),
        h("button", { type: "button", class: "linkish", disabled: busy, onclick: () => editCopy({ op: "add_skills", skills: ref.skills }) }, t("Add them"))))));
}

// ================================================================ the changes to push (git-style diffs)
function pushArea(v) {
  const site = fillSite();
  const p = v.pending;
  // what the last push got done (those are no longer waiting: the site has them)
  const ids = new Set(p.map((i) => i.id));
  const done = Object.entries(v.applied || {}).filter(([id, a]) => a.state === "done" && !ids.has(id));
  const doneLine = done.length > 0 && h("div", { class: "fill-banner ok" }, icon("check"), h("span", { class: "nb-text" },
    t("{n} change is on {site} now.", { n: done.length, site: site.name }, "{n} changes are on {site} now.")));
  if (!p.length) {
    return h("div", { class: "fill-plan" }, doneLine, h("div", { class: "fill-card fill-start" }, h("h2", null, t("Nothing to push")),
      h("p", { class: "muted" }, t("Your copy says what {site} says. Edit the copy, and the changes show up here.", { site: site.name }))));
  }
  const groups = [];
  for (const sec of ["basics", "form", "experience", "projects", "education", "awards", "skills", "attachment"]) {
    const list = p.filter((i) => i.section === sec);
    if (list.length) groups.push(h("div", { class: "fill-group" }, h("div", { class: "fg-title" }, t(SECTION_NAMES[sec])), list.map((i) => pushItem(v, i))));
  }
  return h("div", { class: "fill-plan" },
    h("div", { class: "fp-head" },
      h("span", null, h("b", null, t("{n} change waits to go up", { n: p.length }, "{n} changes wait to go up"))),
      h("span", { class: "spacer" }),
      p.length > 1 && h("button", { class: "btn sm ghost", onclick: () => saveTicks(Object.fromEntries(p.map((i) => [i.id, true]))) }, t("Tick all")),
      p.length > 1 && h("button", { class: "btn sm ghost", onclick: () => saveTicks(Object.fromEntries(p.map((i) => [i.id, false]))) }, t("Untick all"))),
    doneLine,
    groups);
}

function pushLabel(i) {
  if (i.section === "basics") return fieldName("basics", i.item);
  if (i.section === "skills") return t("Skills");
  return i.label;
}

function pushItem(v, i) {
  const site = fillSite();
  const busy = (v.applying || []).includes(i.id);
  const open = F.open["push:" + i.id] ?? true;
  const a = i.applied;
  const box = h("button", { type: "button", class: "check" + (i.checked ? " on" : ""), role: "checkbox", "aria-checked": String(i.checked),
    disabled: busy, "aria-label": pushLabel(i),
    onclick: () => saveTicks({ [i.id]: !i.checked }) });
  const key = "push:" + i.id;
  return h("div", { class: "fi op-" + i.op + (i.checked ? "" : " off"), "data-id": i.id },
    h("div", { class: "fi-row" },
      box,
      h("span", { class: "fi-op" }, t(OPS[i.op])),
      h("button", { type: "button", class: "fi-label", "aria-expanded": String(open), onclick: () => { F.open[key] = !open; paintFill(); } },
        h("span", { class: "fi-name" }, pushLabel(i)),
        i.op === "update" && i.site_label && i.site_label !== i.label && h("span", { class: "fi-was" }, t("on {site}: {label}", { site: site.name, label: i.site_label }))),
      !a && h("span", { class: "fi-via", "data-via": i.via,
        title: i.via === "recipe" ? t("A recipe recorded the first time the AI made this kind of change replays it in seconds, then reads {site} back to check it.", { site: site.name })
          : t("No recipe for this kind of change yet: the AI makes it in the browser and records one.") },
      icon(i.via === "recipe" ? "bolt" : "sparkle"), i.via === "recipe" ? t("By recipe, no AI") : t("By the AI")),
      a && h("span", { class: "fi-state s-" + a.state, title: a.note || null }, a.state === "doing" ? h("span", { class: "spin" }) : null, t(APPLIED[a.state] || a.state)),
      // the personal part and the file follow the applicant details and the resume: changed there, not undone here
      (i.section === "form" || i.section === "attachment") ? null
        : h("button", { type: "button", class: "btn sm ghost", disabled: busy, title: t("Put back what {site} has", { site: site.name }),
          onclick: () => editCopy({ op: "revert", change: i.id }) }, icon("rewind"), t("Undo")),
      h("button", { type: "button", class: "btn icon sm ghost", title: open ? t("Hide the fields") : t("Show the fields"), onclick: () => { F.open[key] = !open; paintFill(); } }, icon(open ? "up" : "down"))),
    a && a.state === "failed" && a.note && h("div", { class: "fi-note" }, icon("alert"),
      h("span", { class: "fi-note-text" },
        a.by === "recipe" && a.step ? t("Stopped at step {n} ({step}): {error}", { n: a.step, step: a.what, error: a.note }) : a.note,
        a.by === "recipe" && !a.saved ? " " + t("Nothing was saved.") : ""),
      a.by === "recipe" && a.kind !== "signed_out" && a.kind !== "unsafe" && h("button", { type: "button", class: "btn sm fi-redo",
        disabled: !ui.chat.available || (v.applying || []).length > 0 || !!F.starting[site.id], title: ui.chat.available ? null : missingAgentText(), onclick: () => redoByAI(i) },
      icon("sparkle"), t("Let the AI do it and record the recipe anew"))),
    i.empty && h("div", { class: "fi-note" }, icon("alert"), h("span", { class: "fi-note-text" }, t("This entry has nothing filled in yet. Complete it in the copy, or untick it."))),
    i.section === "form" && h("div", { class: "fi-note quiet" }, i.sensitive && icon("shield"),
      h("span", { class: "fi-note-text" }, i.sensitive ? t("Typed into {site} by Resume Studio itself; never shown to the AI.", { site: site.name }) + " " : "",
        h("button", { type: "button", class: "linkish", onclick: openPersonalInfo }, t("Change it in Applicant information")))),
    open && h("div", { class: "fi-body" }, i.fields.map((f) => {
      const shown = (s) => (DATE_FIELDS.has(f.name) && s === "present" ? t("present") : s || "");
      return h("div", { class: "ff" },
        h("div", { class: "ff-name" }, i.section === "skills" ? t("Skills") : i.section === "form" ? f.name
          : i.section === "attachment" ? t("Resume file") : fieldName(i.section, f.name), h("span", { class: "spacer" }),
          f.limit && h("span", { class: "ff-count" + (f.over ? " over" : "") }, `${(f.to || "").length.toLocaleString()} / ${f.limit.toLocaleString()}`)),
        diffEl(shown(f.from), shown(f.to), i.id + "|" + f.name, F.unfolded),
        f.bad_date && h("div", { class: "ff-warn" }, t("This date cannot be read. Pick a month.")),
        f.over && h("div", { class: "ff-warn" }, t("{site} takes at most {n} characters here: shorten it before it goes up.", { site: site.name, n: f.limit.toLocaleString() })));
    })));
}
function autosizeFull(ta) { ta.style.height = "auto"; ta.style.height = ta.scrollHeight + 2 + "px"; }

// The site switcher: one dropdown, searchable, the platforms first and then the companies' careers sites, so it
// holds three sites or three hundred (a row of tabs ran out of room once companies came in, 2026-11-15).
function siteState(s) {
  return s.signed_out ? t("Sign in") : s.check_error ? t("The last check didn't finish.") : !s.synced_at ? t("Not read yet")
    : s.conflicts ? t("{n} conflict", { n: s.conflicts }, "{n} conflicts") : s.changes ? t("{n} change to push", { n: s.changes }, "{n} changes to push") : "";
}
function paintFillSites() {
  const box = $("#fill-sites");
  if (!box) return;
  const site = fillSite();
  // no list of sites here: another site is opened from where this one was (its list, or its company's page)
  box.dataset.site = site.id;
  box.replaceChildren(
    h("button", { class: "btn sm", id: "fill-open-site", disabled: (F.browser || {}).found === false, title: t("Show {site} in Resume Studio's browser", { site: site.name }),
      onclick: openSite }, icon("external"), t("Open {site}", { site: site.name })),
    h("button", { class: "btn sm icon ghost", id: "fill-site-settings", title: t("More"), "aria-label": t("More"), onclick: (e) => siteMenu(e.currentTarget, site) }, icon("more")));
}

// ================================================================ the user's sites
function siteMenu(anchor, s) {
  const v = fillView();
  const reading = !!(v && v.reading) || !!F.starting[s.id];
  // the platforms' order (the switcher's, and which one opens first) stays the user's to set
  const list = platformSites();
  const i = list.findIndex((x) => x.id === s.id);
  const at = (x) => F.sites.findIndex((y) => y.id === x.id);
  openMenu(anchor, [
    v && v.synced && { label: t("Let AI read {site} again and record the route anew", { site: s.name }), icon: "sparkle", onClick: learnRoute, disabled: !ui.chat.available || reading },
    { label: t("Site settings…"), icon: "settings", onClick: () => siteDialog(s) },
    s.kind !== "company" && { label: t("Add a site"), icon: "plus", onClick: () => siteDialog(null) },
    s.kind !== "company" && i > 0 && { label: t("Move up"), icon: "up", onClick: () => moveSite(s, at(list[i - 1])) },
    s.kind !== "company" && i >= 0 && i < list.length - 1 && { label: t("Move down"), icon: "down", onClick: () => moveSite(s, at(list[i + 1])) },
    "sep",
    // a company's site goes with its company (removed from the company's page); a platform leaves the list
    s.kind !== "company" && { label: t("Remove from the list"), icon: "trash", danger: true, onClick: () => removeSite(s) },
  ].filter(Boolean).filter((x, i, a) => x !== "sep" || (i > 0 && i < a.length - 1)), { align: "end" });
}

async function moveSite(s, index) {
  try { F.sites = (await api("PUT", `/api/autofill/${encodeURIComponent(s.id)}/settings`, { index })).sites; }
  catch (e) { toast(e.message); }
  paintFillSites();
}

async function removeSite(s) {
  const ok = await modal({ title: t("Remove {site} from the list?", { site: s.name }),
    message: t("Nothing changes on {site} itself. What the AI read there and your ticks stay saved: add the site again to get them back.", { site: s.name }),
    ok: t("Remove"), danger: true });
  if (!ok) return;
  F.gone = s.id;   // its "changed" event may come before this answer: nothing asks for it meanwhile
  try { const r = await api("DELETE", "/api/autofill/" + encodeURIComponent(s.id)); F.sites = r.sites; F.presets = r.presets; }
  catch (e) { toast(e.message); return; }
  finally { F.gone = null; }
  delete F.view[s.id];
  fillSitesChanged();
}

// the list gained or lost a site: show one that is on it (a new one, if given)
async function fillSitesChanged(pick = null) {
  if (pick) { F.site = pick; H.tab = "platforms"; H.page = { kind: "platform", id: pick }; storeHunt(); }
  const gone = !F.sites.some((s) => s.id === F.site);
  const was = gone && F.view[F.site] && F.view[F.site].site;   // what the page on screen showed
  if (F.sites.length && gone) F.site = (platformSites()[0] || F.sites[0]).id;
  // the site whose page was open is gone: a company's goes back to its company; a platform's to the next one's
  // page (none left: the table)
  if (H.page && H.page.kind === "platform" && !F.sites.some((s) => s.id === H.page.id)) {
    H.page = was && was.kind === "company" ? { kind: "company", id: was.company }
      : platformSites().length ? { kind: "platform", id: F.site } : null;
    if (H.page && H.page.kind === "company") H.tab = "companies";
    storeHunt();
  }
  store("fill-site", F.sites.length ? F.site : null);
  F.open = {};
  if (W.ws !== "fill") return;
  if (H.page && H.page.kind === "company") { paintFill(); await loadHuntPage(); paintFill(); }
  else if (F.sites.length) { paintFill(); await loadFillSite(F.site); } else paintFill();
  renderWsTools();
  if (!ui.chat.messages.length && !ui.chat.running) renderChat();
}

function noSitesCard() {
  return h("div", { class: "fill-card fill-start" },
    h("h2", null, t("Which sites do you keep a profile on?")),
    h("p", { class: "muted" }, t("Add the sites whose profile should say what your resume says. Resume Studio knows a few; any other works too: the AI finds its way around the first time it reads it.")),
    h("div", { class: "row wrap" },
      (F.presets || []).map((p) => h("button", { class: "btn", onclick: () => addSite({ preset: p.id }) }, icon("plus"), p.name)),
      // the sites it knows are one click each; "another" is the less likely path, so it doesn't outshine them
      h("button", { class: "btn ghost", onclick: () => siteDialog(null) }, icon("plus"), t("Another site…"))));
}

async function addSite(body) {
  if (F.adding) return false;   // the second press of a double click
  F.adding = true;
  try {
    const had = (F.sites || []).map((s) => s.id);
    const r = await api("POST", "/api/autofill/sites", body);
    F.sites = r.sites; F.presets = r.presets;
    await flushTyping();
    if (had.includes(r.site.id)) toast(t("{site} is already in the list", { site: r.site.name }));
    await fillSitesChanged(r.site.id);
    return true;
  } catch (e) { toast(e.message, { ms: 7000 }); return false; }
  finally { F.adding = false; }
}

// add a site (s = null) or change one; nothing is saved before "Add" / "Done"
function siteDialog(s) {
  const root = $("#modal-root");
  if (root.firstChild) return;
  const preset = s && s.preset ? (F.presets || []).find((p) => p.id === s.preset) : null;
  const ls = langs();
  let lang = s ? s.lang : "";
  const name = h("input", { id: "site-name", value: s ? s.name : "", placeholder: preset ? preset.name : t("e.g. SEEK, 猎聘, 实习僧"), spellcheck: "false" });
  const home = h("input", { id: "site-home", value: s ? s.home : "", placeholder: preset ? preset.home : "https://", spellcheck: "false", inputmode: "url" });
  const notes = h("textarea", { id: "site-notes", rows: 3, spellcheck: "false",
    placeholder: t("e.g. My online resume is under 我的 → 在线简历. Keep descriptions under 300 characters.") }, s ? s.notes || "" : "");
  const close = () => { root.replaceChildren(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => {
    if (e.key === "Escape") close();
    if (e.key === "Enter" && !e.isComposing && (e.target === name || e.target === home)) { e.preventDefault(); done(); }
  };
  document.addEventListener("keydown", onKey);
  // a company's site: its name and address are the company's (changed on its page), the rest is the site's
  const co = !!(s && s.kind === "company");
  const done = async () => {
    const body = { ...(co ? {} : { name: name.value, home: home.value }), notes: notes.value, ...(lang ? { lang } : {}) };
    if (s) {
      try { const r = await api("PUT", `/api/autofill/${encodeURIComponent(s.id)}/settings`, body); F.sites = r.sites; F.presets = r.presets; }
      catch (e) { toast(e.message, { ms: 7000 }); return; }
      close();
      await loadFillSite(F.site);
      paintFillSites();
      return;
    }
    if (!home.value.trim()) { toast(t("Give the site's address: the page with your profile, or its home page")); home.focus(); return; }
    if (await addSite(body)) close();
  };
  const presetRow = !s && (F.presets || []).some((p) => !p.added) && h("div", { class: "field" },
    h("label", null, t("Sites Resume Studio knows"), h("span", { class: "hint" }, t("Each comes with notes for the AI about its editor"))),
    h("div", { class: "row wrap" }, F.presets.filter((p) => !p.added).map((p) =>
      h("button", { class: "btn", onclick: async () => { if (await addSite({ preset: p.id })) close(); } }, icon("plus"), p.name))));
  root.replaceChildren(h("div", { class: "modal-back", onmousedown: besideDialog(() => close()) },
    h("div", { class: "modal site-dialog", role: "dialog", "aria-modal": "true", "aria-label": s ? t("Site settings") : t("Add a site") },
      h("h3", null, s ? t("{site} settings", { site: s.name }) : t("Add a site")),
      presetRow,
      !s && presetRow && h("div", { class: "fd-or" }, t("or any other site")),
      !co && h("div", { class: "field" }, h("label", { for: "site-name" }, t("Name")), name),
      !co && h("div", { class: "field" }, h("label", { for: "site-home" }, t("Address"),
        h("span", { class: "hint" }, t("The page with your profile, or the site's home page: the AI finds the profile from there"))), home),
      ls.length > 1 && h("div", { class: "field" }, h("label", null, t("Resume language"), h("span", { class: "hint" }, t("What the profile usually gets; you can switch it on the page too"))),
        uiSeg(ls.map((l) => ({ value: l, label: langName(l) })), lang || ls[0], (l) => { lang = l; }, { label: t("Resume language") })),
      h("div", { class: "field" }, h("label", { for: "site-notes" }, t("Notes for the AI"),
        h("span", { class: "hint" }, t("Optional: where things are on this site, what to watch out for. The AI reads them every time"))), notes),
      s && !s.preset && h("p", { class: "muted" }, s.learned
        ? t("The AI learned what this site has when it last read it: {list}.", { list: s.sections.map((x) => t(SECTION_NAMES[x] || x)).join(", ") })
        : t("The AI works out which sections and limits this site has the first time it reads it.")),
      h("div", { class: "acts" },
        s && !co && h("button", { class: "btn danger-soft", onclick: () => { close(); removeSite(s); } }, icon("trash"), t("Remove from the list")),
        h("span", { class: "spacer" }),
        h("button", { class: "btn", onclick: close }, t("Cancel")),
        h("button", { class: "btn primary", onclick: done }, s ? t("Done") : t("Add"))))));
  setTimeout(() => (co ? notes : name).focus(), 0);
}


function paintFillBrowser() {
  const box = $("#fill-browser");
  if (!box) return;
  const b = F.browser || { state: "off" };
  const v = fillView();
  const site = fillSite();
  // The browser's state and its controls live in one place, the chip at the top right of the window; here only
  // what stops this site's work: a sign-in it needs (one way to do it), or a browser that can't run.
  const out = [];
  if (v && v.signed_out && b.state !== "signin") out.push(signInBanner(site, v.reading, b));
  if (!b.found) {
    out.push(h("div", { class: "fill-banner warn" }, icon("alert"),
      h("span", { class: "nb-text" }, t("Autofill needs Google Chrome or Microsoft Edge on this computer. Install one, then come back here."))));
  } else if (b.state === "error") {
    out.push(h("div", { class: "fill-banner warn" }, icon("alert"), h("span", { class: "nb-text" }, t("The browser didn't start: {error}", { error: b.error })),
      h("button", { class: "btn sm", onclick: showBrowser }, icon("refresh"), t("Try again"))));
  }
  box.replaceChildren(...out);
}

// "{site} wants you to sign in": one button that takes the user to the sign-in page; a site that refuses a driven
// browser (a code that never arrives) has its way round as a quiet link, not a second button
function signInBanner(site, reading, b) {
  return h("div", { class: "fill-banner warn", id: "fill-signin" }, icon("user"),
    // while the AI's read waits for the sign-in (browser.py wait-signed-in) it goes on by itself: never "read again"
    h("span", { class: "nb-text" }, reading
      ? t("{site} wants you to sign in. Sign in in the browser window, then choose “I've signed in” on the bar at the bottom of the page: the AI then goes on reading.", { site: site.name })
      : t("{site} wants you to sign in. Sign in in the browser window (Resume Studio's browser remembers it), then read the profile again.", { site: site.name }),
      " ", h("button", { class: "linkish", title: t("For a site that refuses to sign in (a code that never arrives): the same browser, not controlled by Resume Studio"),
        onclick: () => signInMode(/^https?:/.test((b || {}).url || "") ? b.url : site.home) }, t("No code arriving?"))),
    h("button", { class: "btn sm primary", onclick: openSite }, icon("external"), t("Sign in to {site}", { site: site.name })));
}


function paintFillFoot() {
  const el = $("#fill-foot");
  if (!el) return;
  const v = fillView();
  if (!v || !v.synced) { el.replaceChildren(); el.classList.add("hidden"); return; }
  el.classList.remove("hidden");
  const site = fillSite();
  const ticked = v.pending.filter((i) => i.checked);
  const over = ticked.some((i) => i.fields.some((f) => f.over));
  const unread = ticked.filter((i) => i.fields.some((f) => f.bad_date)), empty = ticked.some((i) => i.empty);
  const starting = F.starting[site.id];
  const nc = Object.keys(v.conflicts).length;
  const applying = (v.applying || []).length > 0;
  const byRecipe = ticked.filter((i) => i.via === "recipe").length;
  const needAI = ticked.length - byRecipe;
  el.replaceChildren(...[
    h("span", { class: "ff-sum" }, v.pushing ? t("Making the changes by the recorded recipes, without AI. Each one is read back from {site}.", { site: site.name })
      : applying ? t("The AI is making the changes in the browser; follow along in the chat.")
      : F.tab === "push" && needAI && !ui.chat.available ? missingAgentText()
      : F.tab === "push" && ticked.length && byRecipe && !nc && !over && !unread.length && !empty
        ? (needAI ? t("{n} by recipe in seconds, {m} by the AI", { n: byRecipe, m: needAI })
          : t("{n} change ticked, all by recipe, without AI", { n: byRecipe }, "{n} changes ticked, all by recipe, without AI"))
      : nc ? t("Settle the {n} conflict first.", { n: nc }, "Settle the {n} conflicts first.")
      : over ? t("Some text is over {site}'s limit.", { site: site.name })
      : unread.length ? t("The dates of these entries cannot be read. Pick a month for each first: {items}", { items: unread.map((i) => i.label).join(listSep()) })
      : empty ? t("A new entry has nothing filled in yet. Complete it or untick it first.")
      : !v.pending.length ? t("Your copy says what {site} says.", { site: site.name })
      : F.tab === "push" ? (ticked.length ? t("{n} change ticked", { n: ticked.length }, "{n} changes ticked") : t("Nothing ticked"))
      : t("{n} change waits to go up", { n: v.pending.length }, "{n} changes wait to go up")),
    h("span", { class: "spacer" }),
    applying && h("button", { class: "btn", onclick: showBrowser }, t("Show the browser")),
    F.tab !== "push" && v.pending.length > 0 && h("button", { class: "btn primary", id: "fill-review", onclick: () => setFillTab("push") },
      t("Review and push ({n})", { n: v.pending.length })),
    F.tab === "push" && h("button", { class: "btn primary", id: "fill-apply", "aria-busy": starting === "apply" && "true", disabled: applying || !!starting || over || unread.length > 0 || empty || nc > 0 || !ticked.length || (needAI > 0 && !ui.chat.available), onclick: applyPlan },
      icon(ticked.length && !needAI ? "bolt" : "sparkle"),t("Make these changes on {site}", { site: site.name }))].filter(Boolean));
}
// ================================================================ the workspace frame
// What the browser is doing, the same everywhere it is shown: off; in the background (no window), working or idle;
// in a window. Working keeps showing a moment after the last command, so a chat's commands one after another
// read as one stretch of work rather than a flicker.
let browserWorkUntil = 0, browserWorkTimer = 0;
function browserMode(b) {
  b = b || {};
  if (b.state === "starting") return "starting";
  if (b.state === "signin") return "plain";   // the same profile in an ordinary window Resume Studio doesn't control
  if (b.state !== "running") return "off";
  if (b.shown) return "window";
  const now = Date.now();
  if (b.working) browserWorkUntil = now + 3000;
  if (b.working || now < browserWorkUntil) {
    clearTimeout(browserWorkTimer);
    // the dots themselves, not a repaint: the bar isn't redrawn while a tip or menu hangs off it
    if (!b.working) browserWorkTimer = setTimeout(() => {
      if (browserMode(F.browser) !== "background") return;
      document.querySelectorAll(".fb-dot.work").forEach((d) => d.classList.remove("work"));
      const here = $("#browser-here");
      if (here) here.dataset.mode = "background";
    }, browserWorkUntil - now + 50);
    return "working";
  }
  return "background";
}
function browserDot(mode) {
  return h("span", { class: "fb-dot " + ({ starting: "busy", working: "on bg work", background: "on bg", window: "on win", plain: "on win" }[mode] || "") });
}

// The browser's state is the button that shows it (user, 2026-11-09): one chip, right of the bar, the status and
// what it does in one place; its ▾ holds the rest and is always there, greyed while the browser is off, so nothing
// moves when the browser opens or closes. The dot pulses only while the AI works in it.
function renderFillTools(el) {
  const b = F.browser || {};
  const mode = browserMode(b);
  const plain = mode === "plain";
  const page = plain ? plainSiteName(b) : pageName(b) || t("Resume Studio's browser");
  const running = b.state === "running";
  const tip = mode === "working" || mode === "background" ? t("Running in the background with no window, so it doesn't get in your way. Click to show it.")
    : mode === "window" ? t("Open in a window of its own. Click to bring it to the front.")
    : plain ? (b.signin_purpose === "browse"
      ? t("{site} is open in a separate browser window. Resume Studio doesn't control it, so the site's security check lets it through. Checking for updates or making changes closes it first. Click to switch to it.", { site: page })
      : t("{site} is open in a separate browser window for signing in. Click to switch to it.", { site: page }))
    : mode === "starting" ? "" : t("Click to open Resume Studio's browser");
  // signing in has one place (the site's banner, or the chat that waits for it), so this menu only closes
  const closed = async () => { paintSignin(); paintFillBrowser(); renderWsTools(); };
  const items = [
    running && { label: t("Close the browser"), icon: "x", onClick: async () => { takeBrowser(await api("POST", "/api/browser/stop", {})); closed(); } },
    plain && { label: t("Close this window"), icon: "x", onClick: async () => {
      try { takeBrowser(await api("POST", "/api/browser/stop", {})); } catch (e) { toast(e.message, { ms: 7000 }); }
      closed();
    } },
  ].filter(Boolean);
  el.replaceChildren(
    h("span", { class: "spacer" }),
    h("div", { class: "bchip", id: "browser-here", "data-mode": mode, role: "group", "aria-label": t("Resume Studio's browser") },
      h("button", { class: "bchip-main", id: "browser-show", disabled: b.found === false || mode === "starting", title: tip,
        "aria-label": plain ? t("Switch to the {site} window", { site: page }) : mode === "window" ? t("Switch to the browser") : running ? t("Show the browser") : t("Open the browser"),
        onclick: plain ? frontPlain : showBrowser },
        browserDot(mode),
        mode === "off" || mode === "starting" ? h("span", { class: "bchip-mode" }, mode === "starting" ? t("starting…") : t("The browser isn't open"))
          : [h("span", { class: "bchip-mode" }, plain ? t("Separate window") : mode === "window" ? t("In a window") : t("In the background")),
            h("span", { class: "bchip-sep", "aria-hidden": "true" }, "·"), h("span", { class: "bchip-page" }, page)]),
      h("button", { class: "bchip-menu", title: t("More"), "aria-label": t("More"), disabled: !items.length,
        onclick: (e) => openMenu(e.currentTarget, items, { align: "end", onClose: () => setTimeout(renderWsTools, 0) }) }, icon("chev"))));
}

function fillWelcome() {
  const site = fillSite();
  const onPlatform = H.tab === "platforms" && H.page && H.page.kind === "platform";
  const company = H.page && H.page.kind === "company" && H.view && H.view.company ? H.view.company.name : "";
  const suggest = onPlatform ? [
    t("Does my {site} profile sell me well for the roles I want?", { site: site.name }),
    t("Add my newest project to {site}", { site: site.name }),
  ] : [
    t("What's next this week, and what's overdue?"),
    company ? t("Tell me about {company}: how it is doing and its prospects", { company }) : t("Which of my applications have gone quiet?"),
    t("I passed the first interview at {company}; the second is next Tuesday", { company: company || "Xinghe" }),
  ];
  return h("div", { class: "chat-welcome" },
    h("div", { class: "t" }, onPlatform ? t("{agent}, with Resume Studio's browser", { agent: agentOf().short }) : t("{agent}, with your applications", { agent: agentOf().short })),
    h("div", null, !ui.chat.available ? missingAgentText()
      : onPlatform ? t("In these chats {agent} can look at and work in the browser on the right: reading a profile, changing one thing, checking a page. It changes a site only when you ask.", { agent: agentOf().short })
      : t("Tell {agent} what happened and it updates the tables; ask about a company and it finds out, with sources. It can also work in Resume Studio's browser.", { agent: agentOf().short })),
    ui.chat.available && h("div", { class: "suggest" }, suggest.map((s) => h("button", { onclick: () => sendChat(s) }, s))));
}
