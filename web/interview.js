// The Interviews workspace (docs/INTERVIEW.md): one interview per application of the tracker, plus the general
// preparation. The middle column lists its questions by category, the questions about each resume entry among them;
// the right column is the question picked: its answer, how ready the user is with it, what it rests on in the resume
// and the follow-ups. An entry's questions stay on the entry (resume.yaml), so every application it goes out with
// shares them; the others are the interview's own (interview/store.py).
"use strict";

const IV = {
  data: null,          // GET /api/interviews: {interviews: [{id, app, questions, info}], cats, general}
  cur: null,           // the interview open (kept per window: store "iv-cur"); read once the page's scripts are in
  sel: null,           // the question open on the right: {src: "iv" | <entry id>, path: [2, 0]}
  filter: "all",       // all | todo | weak | ready
  hidden: null,        // answers hidden to practise, each opening on its own (store "iv-hidden")
  seen: new Set(),     // answers opened while hidden
  focus: null,         // an entry to bring into view once painted (opened from the resume)
  instr: "",           // the optional focus typed before Predict
  pending: new Map(),  // "src|path|field" -> text typed and not saved yet
  timers: new Map(),
};
const IV_ORDER = ["intro", "entry", "tech", "behavior", "company", "reverse"];
const ivCatName = (c) => ({ intro: t("Self-introduction"), entry: t("Your experience"), tech: t("Technical fundamentals"),
  behavior: t("Behavioural questions"), company: t("The company and the role"), reverse: t("Your questions for them") }[c] || c);
const ivCatHint = (c) => ({ intro: t("The one-minute and three-minute versions, built for this role"),
  entry: t("What the interviewer will drill into on each entry of the resume; shared by every application it goes out with"),
  tech: t("The fundamentals the role and your skills invite"), behavior: t("Teamwork, conflict, failure, pressure; answered in STAR order"),
  company: t("Why this company, why this role, what you know of their business"), reverse: t("What you ask at the end") }[c] || "");
const ivStatusName = (s) => ({ todo: t("Not prepared"), weak: t("Needs work"), ready: t("Prepared") }[s] || s);
const ivStatus = (q) => (q && q.status) || "todo";

// what this window remembers, read when first needed (web/app.js's store() loads after this file)
function ivInit() {
  if (IV.cur === null) IV.cur = store("iv-cur") || "G";
  if (IV.hidden === null) IV.hidden = store("iv-hidden") === "1";
}

async function loadInterviews() {
  ivInit();
  try { IV.data = await api("GET", "/api/interviews"); } catch (_) { return; }
  if (!ivList().some((x) => x.id === IV.cur)) IV.cur = IV.data.general;
  if (W.ws !== "interview") return;
  paintInterview();
  renderWsTools();
}

function listenInterview(es) {
  es.addEventListener("interview", () => loadInterviews());
  es.addEventListener("hunt", () => { if (IV.data) loadInterviews(); });   // a role renamed, a round booked
}

const ivList = () => (IV.data && IV.data.interviews) || [];
const ivCur = () => (ivInit(), ivList()).find((x) => x.id === IV.cur) || ivList()[0] || null;
const ivIsGeneral = (iv) => !iv || !iv.app;
function ivName(iv) {
  if (ivIsGeneral(iv)) return t("General preparation");
  const i = iv.info || {};
  return i.gone ? t("A deleted application") : [i.company, i.role].filter(Boolean).join(" / ");
}

// the entries an interview drills into: the subset its application goes out with, else every entry. A list
// section's items (languages, frameworks) are not experiences to drill into: shown only once they have questions
function ivEntries(iv) {
  const sid = iv && iv.info && iv.info.subset;
  const v = sid && sid !== ALL ? subsets().find((x) => x.id === sid) : null;
  const all = v ? (v.entries || []).map((id) => entryById(String(id))).filter(Boolean) : entries();
  return all.filter((e) => (e.interview || []).length || (sectionById(e.section) || {}).kind !== "list");
}

// a question's list and the question itself, wherever it is kept
function ivSource(src) {
  if (src === "iv") { const iv = ivCur(); return iv ? iv.questions : []; }
  const e = entryById(src);
  return (e && e.interview) || [];
}
function ivAt(src, path) {
  let q = null;
  path.forEach((i, n) => { q = (n ? (q && q.follow_ups) || [] : ivSource(src))[i] || null; });
  return q;
}
const ivCount = (xs) => (xs || []).reduce((n, x) => n + 1 + ivCount(x.follow_ups), 0);

// ---------------------------------------------------------------- saving
const ivKey = (src, path, field) => `${src}|${path.join(".")}|${field}`;
function ivVal(src, path, field, q) {
  const k = ivKey(src, path, field);
  return IV.pending.has(k) ? IV.pending.get(k) : (q && q[field]) || "";
}
const ivUrl = (src) => (src === "iv" ? `/api/interviews/${encodeURIComponent(IV.cur)}/questions` : `/api/entries/${encodeURIComponent(src)}/questions`);

// what is typed shows at once and is saved a moment later, one field at a time (never the whole list), so what the
// AI or the resume editor changes meanwhile stays
function ivType(src, path, field, value) {
  const k = ivKey(src, path, field);
  const iid = IV.cur;
  IV.pending.set(k, value);
  const q = ivAt(src, path);
  if (q) q[field] = value;
  setSaveStatus(t("Unsaved"));
  clearTimeout(IV.timers.get(k));
  IV.timers.set(k, setTimeout(() => ivFlush(k, src, path, field, iid), 500));
}
async function ivFlush(k, src, path, field, iid) {
  IV.timers.delete(k);
  if (!IV.pending.has(k)) return;
  const value = IV.pending.get(k);
  const url = src === "iv" ? `/api/interviews/${encodeURIComponent(iid)}/questions` : ivUrl(src);
  setSaveStatus(t("Saving…"));
  try {
    await api("PUT", url, { path, [field]: value });
    if (IV.pending.get(k) === value) IV.pending.delete(k);
    if (!IV.pending.size) setSaveStatus(t("Saved"));
  } catch (e) {
    IV.pending.delete(k);
    setSaveStatus(e.message, true);
    toast(e.message);
  }
}
async function ivFlushAll() {
  await Promise.all([...IV.timers.keys()].map((k) => {
    clearTimeout(IV.timers.get(k));
    const [src, p, field] = k.split("|");
    return ivFlush(k, src, p.split(".").map(Number), field, IV.cur);
  }));
}

async function ivSetStatus(src, path, status) {
  const q = ivAt(src, path);
  if (!q) return;
  const was = q.status;
  if (status === "todo") delete q.status; else q.status = status;
  paintInterview();
  try { await api("PUT", ivUrl(src), { path, status }); }
  catch (e) { if (was) q.status = was; else delete q.status; paintInterview(); toast(e.message); }
}

// a new question (or, with `path`, a follow-up of that one): the field to type it in takes the focus
async function ivAdd(src, { cat = null, path = null } = {}) {
  await ivFlushAll();
  let r;
  try { r = await api("POST", ivUrl(src), { cat, q: "", path }); } catch (e) { toast(e.message); return; }
  if (src === "iv") IV.data = r;
  else { applyState(r); syncEditor(); scheduleRender(); }
  const list = path ? (ivAt(src, path).follow_ups || []) : ivSource(src);
  if (!path) IV.sel = { src, path: [list.length - 1] };
  IV.filter = "all";
  paintInterview();
  const sel = path ? `.iv-fu[data-path='${JSON.stringify([...path, list.length - 1])}'] > .iv-fu-q` : ".iv-detail .iv-qtext";
  setTimeout(() => { const el = $(sel); if (el) el.focus(); }, 0);
}

async function ivRemove(src, path) {
  const q = ivAt(src, path);
  if (!q) return;
  const n = ivCount(q.follow_ups);
  const ok = await modal({ title: n ? t("Delete this question and its {n} follow-ups?", { n }) : t("Delete this question?"), ok: t("Delete"), danger: true });
  if (!ok) return;
  await ivFlushAll();
  let r;
  try { r = await api("POST", ivUrl(src) + "/remove", { path }); } catch (e) { toast(e.message); return; }
  if (src === "iv") IV.data = r;
  else { applyState(r); syncEditor(); scheduleRender(); }
  if (IV.sel && IV.sel.src === src && path.length === 1 && IV.sel.path[0] === path[0]) IV.sel = null;
  paintInterview();
}

// ---------------------------------------------------------------- the AI
const ivScopeCount = (iv) => ivCount(iv.questions) + ivEntries(iv).reduce((n, e) => n + ivCount(e.interview), 0);

async function ivPredict() {
  const iv = ivCur();
  if (!iv) return;
  await ivFlushAll();
  const before = ivScopeCount(iv), id = iv.id;
  const check = async () => {
    await Promise.all([loadInterviews(), refresh()]);
    const now = ivList().find((x) => x.id === id);
    const added = now ? ivScopeCount(now) - before : 0;
    return added > 0 ? { ok: true, say: t("{n} question added", { n: added }, "{n} questions added") }
      : { ok: false, say: t("No questions were added; see the chat"), again: t("No question was added yet: add them to the interview and the entries as asked.") };
  };
  aiRun("iv:" + id, () => sendChat(IV.instr.trim(), { action: "iv_predict", interviewId: id, fresh: true }), check);
}

// one question: answered, or followed up
async function ivAsk(src, path, kind) {
  await ivFlushAll();
  const iid = IV.cur, q = ivAt(src, path);
  const before = ivCount(q && q.follow_ups);
  const check = async () => {
    await Promise.all([loadInterviews(), refresh()]);
    const now = ivAt(src, path);
    if (kind === "answer") return now && (now.a || "").trim() ? { ok: true, say: t("Answered") }
      : { ok: false, say: t("The question has no answer yet; see the chat"), again: t("The answer is not in yet: write it as asked.") };
    const n = ivCount(now && now.follow_ups) - before;
    return n > 0 ? { ok: true, say: t("{n} follow-up added", { n }, "{n} follow-ups added") }
      : { ok: false, say: t("No follow-ups were added; see the chat"), again: t("No follow-up was added yet: add them as asked.") };
  };
  const action = src === "iv" ? (kind === "answer" ? "iv_answer" : "iv_probe") : kind === "answer" ? "answer" : "probe";
  aiRun(`ivq:${src}:${path.join(".")}`, () => sendChat("", { action, interviewId: iid, entryId: src === "iv" ? null : src, path, fresh: true }), check);
}

// an entry with no questions yet: predicted for this interview
function ivPredictEntry(eid) {
  const iid = IV.cur, before = ivCount((entryById(eid) || {}).interview);
  const check = async () => {
    await refresh();
    const n = ivCount((entryById(eid) || {}).interview) - before;
    return n > 0 ? { ok: true, say: t("{n} question added", { n }, "{n} questions added") }
      : { ok: false, say: t("No questions were added; see the chat"), again: t("No question was added yet: add them to the entry as asked.") };
  };
  aiRun("entry:" + eid, () => sendChat("", { action: "mock", entryId: eid, interviewId: iid, fresh: true }), check);
}

// ---------------------------------------------------------------- opening it from elsewhere
// Applying: an application's interview, made the first time
async function prepareInterview(a) {
  let r;
  try { r = await api("POST", "/api/interviews", { app: a.id }); } catch (e) { toast(e.message); return; }
  IV.data = r;
  ivPick(r.id);
  setWorkspace("interview");
}

// Resume: an entry's questions, in the interview open (the general one when that one doesn't take the entry)
function openEntryInterview(eid) {
  const iv = ivCur();
  if (iv && !ivEntries(iv).some((e) => e.id === eid)) ivPick(IV.data ? IV.data.general : "G");
  IV.focus = eid;
  const e = entryById(eid);
  IV.sel = e && (e.interview || []).length ? { src: eid, path: [0] } : null;
  IV.filter = "all";
  setWorkspace("interview");
  if (!IV.data) loadInterviews();
}

function ivPick(id) {
  IV.cur = id;
  store("iv-cur", id);
  IV.sel = null;
  IV.seen.clear();
}

// ---------------------------------------------------------------- the page
function paintInterview() {
  ivInit();
  const el = $("#interviewspace");
  if (!el || W.ws !== "interview") return;
  if (!IV.data || !S) {
    el.replaceChildren(h("div", { class: "iv-loading" }, h("p", { class: "muted" }, t("Loading…"))));
    return;
  }
  const keep = (sel) => { const x = el.querySelector(sel); return x ? x.scrollTop : 0; };
  const listTop = keep(".iv-list"), detailTop = keep(".iv-detail");
  const sameQ = el.dataset.sel === JSON.stringify([IV.cur, IV.sel]);
  repaintKeeping(el, () => {
    const folds = openFolds(el);
    el.replaceChildren(ivListPane(), ivGutter(), ivDetailPane());
    reopenFolds(el, folds);
  });
  el.dataset.sel = JSON.stringify([IV.cur, IV.sel]);
  if (!sameQ) renderComposerState();   // the chat's line says which interview and question are open
  el.style.setProperty("--iv-list", (Number(store("iv-list-w")) || 400) + "px");
  const list = el.querySelector(".iv-list"), detail = el.querySelector(".iv-detail");
  if (list) list.scrollTop = listTop;
  if (detail && sameQ) detail.scrollTop = detailTop;
  if (IV.focus) {
    const g = el.querySelector(`.iv-entry[data-entry='${CSS.escape(IV.focus)}']`);
    if (g) { g.scrollIntoView({ block: "start" }); g.classList.add("flash"); setTimeout(() => g.classList.remove("flash"), 1600); }
    IV.focus = null;
  }
}

function ivGutter() {
  const g = h("div", { class: "iv-gutter", role: "separator", "aria-orientation": "vertical", title: t("Drag to resize, double-click to reset") });
  g.addEventListener("dblclick", () => { store("iv-list-w", null); $("#interviewspace").style.setProperty("--iv-list", "400px"); });
  g.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const space = $("#interviewspace"), left = space.getBoundingClientRect().left;
    g.setPointerCapture(e.pointerId);
    g.classList.add("on");
    const move = (ev) => {
      const w = Math.round(Math.max(280, Math.min(space.clientWidth - 360, ev.clientX - left)));
      space.style.setProperty("--iv-list", w + "px");
      store("iv-list-w", String(w));
    };
    const up = () => { g.classList.remove("on"); g.removeEventListener("pointermove", move); g.removeEventListener("pointerup", up); };
    g.addEventListener("pointermove", move);
    g.addEventListener("pointerup", up);
  });
  return g;
}

// ---- the middle column: the interview and its questions
function ivListPane() {
  const iv = ivCur();
  const i = iv.info || {};
  const all = ivItems(iv);
  const counts = { all: all.length, todo: 0, weak: 0, ready: 0 };
  for (const x of all) counts[ivStatus(x.q)]++;
  const nxt = i.next;
  const meta = [
    !ivIsGeneral(iv) && !i.gone && i.status && h("span", { class: "state-chip s-" + i.status }, huntState(i.status)),
    nxt && h("span", { class: "iv-next" }, icon("calendar"), t("Next: {what}, {when}", { what: evTitle(nxt), when: ivWhen(nxt.at) })),
    !ivIsGeneral(iv) && !i.gone && h("button", { class: "btn sm ghost iv-app-link", onclick: () => { setWorkspace("fill"); openHunt("app", iv.app); } }, icon("briefcase"), t("Open the application")),
  ].filter(Boolean);
  const ready = counts.ready;
  const head = h("div", { class: "iv-head" },
    h("h1", { class: "iv-title" }, ivName(iv)),
    ivIsGeneral(iv) ? h("p", { class: "iv-sub" }, t("Questions that come up in most interviews, prepared from your resume as a whole."))
      : i.gone ? h("p", { class: "iv-sub warn" }, t("Its application was deleted from Applying; the questions stay."))
        : meta.length ? h("div", { class: "iv-meta" }, meta) : null,
    all.length > 0 && h("div", { class: "iv-progress", role: "img", "aria-label": t("{n} of {all} prepared", { n: ready, all: all.length }) },
      h("div", { class: "iv-bar" }, h("span", { class: "ready", style: `width:${(100 * ready) / all.length}%` }),
        h("span", { class: "weak", style: `width:${(100 * counts.weak) / all.length}%` })),
      h("span", { class: "iv-pct" }, t("{n} of {all} prepared", { n: ready, all: all.length }))));
  const predict = h("div", { class: "iv-ask" },
    h("input", { class: "iv-instr", value: IV.instr, spellcheck: "false", "aria-label": t("What to focus on (optional)"),
      placeholder: t("Optional: what to focus on, e.g. system design"),
      oninput: (e) => { IV.instr = e.target.value; },
      onkeydown: (e) => { if (e.key === "Enter" && !e.isComposing && ui.chat.available) ivPredict(); } }),
    h("button", { class: "btn primary iv-predict", "data-ai": "iv:" + iv.id, disabled: !ui.chat.available,
      title: ui.chat.available ? t("The AI reads the role's description and your resume, and adds the likely questions with answers") : missingAgentText(),
      onclick: ivPredict }, icon("sparkle"), all.length ? t("Predict more questions") : t("Predict the questions")));
  const bar = h("div", { class: "iv-filter" },
    uiSeg(["all", "todo", "weak", "ready"].map((v) => ({ value: v, label: `${v === "all" ? t("All") : ivStatusName(v)} ${counts[v]}` })), IV.filter,
      (v) => { IV.filter = v; paintInterview(); }, { cls: "sm", label: t("Show") }),
    h("button", { class: "btn sm ghost iv-hide" + (IV.hidden ? " on" : ""), "aria-pressed": String(IV.hidden),
      title: IV.hidden ? t("Answers are hidden: answer out loud first, then open each one") : t("Hide the answers to practise"),
      onclick: () => { IV.hidden = !IV.hidden; store("iv-hidden", IV.hidden ? "1" : null); IV.seen.clear(); paintInterview(); } },
    icon(IV.hidden ? "eyeOff" : "eye"), IV.hidden ? t("Show all answers") : t("Hide answers")));
  const groups = IV_ORDER.map((c) => (c === "entry" ? ivEntryGroup(iv) : ivCatGroup(iv, c))).filter(Boolean);
  return h("div", { class: "iv-list" }, head, predict, bar,
    groups.length ? groups : h("p", { class: "muted iv-none" }, t("No question is marked “{status}”.", { status: ivStatusName(IV.filter) })));
}

const ivWhen = (at) => { const d = new Date(String(at).length > 10 ? at : at + "T00:00"); return isNaN(d) ? at : d.toLocaleString(LOCALE, String(at).length > 10 ? { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" } : { month: "short", day: "numeric" }); };

// every question in the list, in the order shown
function ivItems(iv) {
  const out = [];
  iv.questions.forEach((q, i) => out.push({ src: "iv", path: [i], q }));
  for (const e of ivEntries(iv)) (e.interview || []).forEach((q, i) => out.push({ src: e.id, path: [i], q }));
  return out;
}
const ivShown = (q) => IV.filter === "all" || ivStatus(q) === IV.filter;

function ivGroupHead(name, hint, items, add, extra = null) {
  const ready = items.filter((x) => ivStatus(x) === "ready").length;
  return h("div", { class: "iv-ghead" },
    h("div", { class: "iv-gname" }, h("h2", null, name), items.length > 0 && h("span", { class: "iv-gcount" }, `${ready}/${items.length}`)),
    extra,
    add && h("button", { class: "btn icon sm ghost iv-add", title: t("Add a question"), "aria-label": t("Add a question"), onclick: add }, icon("plus")),
    hint && h("p", { class: "iv-ghint" }, hint));
}

function ivCatGroup(iv, cat) {
  const mine = iv.questions.map((q, i) => ({ q, path: [i] })).filter((x) => x.q.cat === cat);
  const shown = mine.filter((x) => ivShown(x.q));
  if (IV.filter !== "all" && !shown.length) return null;
  return h("section", { class: "iv-group", "data-cat": cat },
    ivGroupHead(ivCatName(cat), mine.length ? "" : ivCatHint(cat), mine.map((x) => x.q), () => ivAdd("iv", { cat })),
    shown.length > 0 && h("div", { class: "iv-qs" }, shown.map((x) => ivRow("iv", x.path, x.q))));
}

function ivEntryGroup(iv) {
  const es = ivEntries(iv);
  const parts = es.map((e) => {
    const qs = (e.interview || []).map((q, i) => ({ q, path: [i] }));
    const shown = qs.filter((x) => ivShown(x.q));
    if (IV.filter !== "all" && !shown.length) return null;
    const name = display(e.title) || entryLabel(e);
    const ready = qs.filter((x) => ivStatus(x.q) === "ready").length;
    return h("div", { class: "iv-entry", "data-entry": e.id },
      h("div", { class: "iv-ehead" },
        h("span", { class: "iv-ename", title: name }, name),
        qs.length > 0 && h("span", { class: "iv-gcount" }, `${ready}/${qs.length}`),
        h("span", { class: "spacer" }),
        !qs.length && ui.chat.available && h("button", { class: "btn sm ghost iv-epredict", "data-ai": "entry:" + e.id, onclick: () => ivPredictEntry(e.id),
          title: t("The AI reads this entry's bullets, notes and project folders") }, icon("sparkle"), t("Predict")),
        h("button", { class: "btn icon sm ghost iv-add", title: t("Add a question"), "aria-label": t("Add a question"), onclick: () => ivAdd(e.id) }, icon("plus"))),
      shown.length > 0 && h("div", { class: "iv-qs" }, shown.map((x) => ivRow(e.id, x.path, x.q))));
  }).filter(Boolean);
  if (IV.filter !== "all" && !parts.length) return null;
  return h("section", { class: "iv-group", "data-cat": "entry" },
    ivGroupHead(ivCatName("entry"), es.some((e) => (e.interview || []).length) ? "" : ivCatHint("entry"), [], null),
    es.length ? parts : h("p", { class: "muted iv-ghint" }, t("The resume has no entries yet.")));
}

function ivRow(src, path, q) {
  const on = IV.sel && IV.sel.src === src && JSON.stringify(IV.sel.path) === JSON.stringify(path);
  const text = ivVal(src, path, "q", q).trim();
  const n = ivCount(q.follow_ups);
  const st = ivStatus(q);
  return h("button", { type: "button", class: "iv-q" + (on ? " on" : ""), "data-src": src, "data-path": JSON.stringify(path), "aria-current": on ? "true" : null,
    onclick: () => { IV.sel = { src, path }; paintInterview(); } },
  h("span", { class: "iv-dot " + st, role: "img", "aria-label": ivStatusName(st), title: ivStatusName(st) }),
  h("span", { class: "iv-qline" + (text ? "" : " ph") }, text || t("(no question written)")),
  n > 0 && h("span", { class: "iv-fn", title: t("{n} follow-up", { n }, "{n} follow-ups") }, `+${n}`));
}

// ---- the right column: the question open
function ivDetailPane() {
  const s = IV.sel;
  const q = s && ivAt(s.src, s.path);
  if (!q) {
    return h("div", { class: "iv-detail empty" }, h("div", { class: "iv-empty" },
      h("p", { class: "t" }, ivItems(ivCur()).length ? t("Pick a question on the left to prepare its answer.") : t("No questions yet.")),
      h("p", null, t("The AI predicts the questions from the role's description and your resume, with answers built only from your own facts; where they run out, it leaves a 【to fill in】 for you."))));
  }
  const { src, path } = s;
  const e = src === "iv" ? null : entryById(src);
  const cat = e ? "entry" : q.cat;
  const st = ivStatus(q);
  const ans = ivVal(src, path, "a", q);
  const qtext = ivVal(src, path, "q", q);
  const ai = (kind) => ui.chat.available && h("button", { class: "btn sm iv-ai-" + kind, "data-ai": `ivq:${src}:${path.join(".")}`,
    onclick: () => ivAsk(src, path, kind) }, icon("sparkle"), kind === "answer" ? t("Answer it") : t("Follow up"));
  const seenKey = `${IV.cur}|${src}|${path.join(".")}`;
  const showAns = !IV.hidden || IV.seen.has(seenKey);
  const answer = showAns
    ? h("textarea", { class: "iv-ans", spellcheck: "false", rows: 6, "aria-label": t("Your answer"), placeholder: t("What you would say, in your own words…"),
      oninput: (ev) => { ivType(src, path, "a", ev.target.value); ivDetailTools(); } }, ans)
    : h("button", { class: "iv-reveal", onclick: () => { IV.seen.add(seenKey); paintInterview(); setTimeout(() => { const a = $(".iv-detail .iv-ans"); if (a) a.focus(); }, 0); } },
      icon("eye"), ans.trim() ? t("Answer out loud first, then show the answer") : t("No answer yet; write one"));
  const tools = h("div", { class: "iv-tools" });
  const ivDetailTools = () => {
    const a = ivVal(src, path, "a", ivAt(src, path)).trim(), qq = ivVal(src, path, "q", ivAt(src, path)).trim();
    tools.replaceChildren(...[!a && qq && ai("answer"), a && ai("probe"),
      h("span", { class: "spacer" }),
      h("button", { class: "btn icon sm ghost danger iv-del", title: t("Delete this question"), "aria-label": t("Delete this question"), onclick: () => ivRemove(src, path) }, icon("trash"))].filter(Boolean));
  };
  ivDetailTools();
  return h("div", { class: "iv-detail" }, h("div", { class: "iv-paper" },
    h("div", { class: "iv-crumb" }, h("span", null, ivCatName(cat)),
      e && h("button", { class: "btn sm ghost iv-entry-link", title: t("Open this entry in Resume"), onclick: () => { setWorkspace("resume"); select("entry", e.id); } },
        display(e.title) || entryLabel(e), icon("external"))),
    h("textarea", { class: "iv-qtext", spellcheck: "false", rows: 1, "aria-label": t("The question"), placeholder: t("What would they ask?"),
      oninput: (ev) => { ivType(src, path, "q", ev.target.value); ivDetailTools(); const row = $(`.iv-q[data-src='${CSS.escape(src)}'][data-path='${JSON.stringify(path)}'] .iv-qline`); if (row) { row.textContent = ev.target.value.trim() || t("(no question written)"); row.classList.toggle("ph", !ev.target.value.trim()); } } }, qtext),
    h("div", { class: "iv-state" }, h("span", { class: "iv-label" }, t("How ready you are")),
      uiSeg(["todo", "weak", "ready"].map((v) => ({ value: v, label: ivStatusName(v) })), st, (v) => ivSetStatus(src, path, v), { cls: "sm iv-status", label: t("How ready you are") })),
    h("div", { class: "iv-block" }, h("div", { class: "iv-label" }, t("Your answer")), answer, tools),
    ivBasis(e, cat),
    h("div", { class: "iv-block iv-fus" },
      h("div", { class: "iv-label row" }, h("span", null, t("Follow-ups")),
        h("button", { class: "btn icon sm ghost iv-fu-add", title: t("Add your own follow-up"), "aria-label": t("Add your own follow-up"), onclick: () => ivAdd(src, { path }) }, icon("plus"))),
      (q.follow_ups || []).length ? h("div", { class: "iv-fu-list" }, q.follow_ups.map((f, i) => ivFollow(src, [...path, i], f)))
        : h("p", { class: "muted iv-fu-none" }, t("What the interviewer asks after hearing your answer. Write the answer first, then let the AI follow up.")))));
}

// what the question rests on: the entry as the resume tells it, or the role's description
function ivBasis(e, cat) {
  const iv = ivCur();
  if (e) {
    const L = (subset() && subset().lang) || langs()[0];
    const bullets = (e.bullets || []).map((b) => getT(b, L) || display(b)).filter(Boolean);
    return h("details", { class: "iv-basis", "data-fold": "iv-basis-entry", open: true },
      h("summary", null, icon("chevRight"), t("What the resume says")),
      bullets.length ? h("ul", { class: "iv-bullets" }, bullets.map((b) => h("li", { html: md(b).replace(/^<p>|<\/p>\s*$/g, "") })))
        : h("p", { class: "muted" }, t("This entry has no bullets yet.")),
      (e.notes || "").trim() && h("div", { class: "iv-facts" }, h("div", { class: "iv-label" }, t("Fact layer")), h("p", null, e.notes.trim())));
  }
  const jd = iv && iv.info && iv.info.jd;
  if (!jd || !["tech", "company", "reverse", "intro"].includes(cat)) return null;
  return h("details", { class: "iv-basis", "data-fold": "iv-basis-jd" },
    h("summary", null, icon("chevRight"), t("Job description")), h("p", { class: "iv-jd" }, jd));
}

function ivFollow(src, path, f) {
  const seenKey = `${IV.cur}|${src}|${path.join(".")}`;
  const showAns = !IV.hidden || IV.seen.has(seenKey);
  const a = ivVal(src, path, "a", f);
  return h("div", { class: "iv-fu", "data-path": JSON.stringify(path), style: `--depth:${path.length - 2}` },
    h("textarea", { class: "iv-fu-q", rows: 1, spellcheck: "false", "aria-label": t("Follow-up"), placeholder: t("What would they ask next?"),
      oninput: (ev) => ivType(src, path, "q", ev.target.value) }, ivVal(src, path, "q", f)),
    showAns ? h("textarea", { class: "iv-fu-a", rows: 1, spellcheck: "false", "aria-label": t("Your answer"), placeholder: t("The answer…"),
      oninput: (ev) => ivType(src, path, "a", ev.target.value) }, a)
      : h("button", { class: "iv-reveal sm", onclick: () => { IV.seen.add(seenKey); paintInterview(); } }, icon("eye"), a.trim() ? t("Show the answer") : t("No answer yet")),
    h("div", { class: "iv-fu-tools" },
      ui.chat.available && a.trim() && h("button", { class: "btn sm ghost", "data-ai": `ivq:${src}:${path.join(".")}`, onclick: () => ivAsk(src, path, "probe") }, icon("sparkle"), t("Follow up")),
      ui.chat.available && !a.trim() && ivVal(src, path, "q", f).trim() && h("button", { class: "btn sm ghost", "data-ai": `ivq:${src}:${path.join(".")}`, onclick: () => ivAsk(src, path, "answer") }, icon("sparkle"), t("Answer it")),
      h("button", { class: "btn icon sm ghost", title: t("Add your own follow-up"), "aria-label": t("Add your own follow-up"), onclick: () => ivAdd(src, { path }) }, icon("plus")),
      h("button", { class: "btn icon sm ghost danger", title: t("Delete this question"), "aria-label": t("Delete this question"), onclick: () => ivRemove(src, path) }, icon("trash"))),
    (f.follow_ups || []).map((x, i) => ivFollow(src, [...path, i], x)));
}

// ---------------------------------------------------------------- the top bar
function renderInterviewTools(el) {
  if (!IV.data) { el.replaceChildren(); return; }
  if (!H.data && !H.loading) loadHunt({ quiet: true }).then(() => { if (W.ws === "interview") renderWsTools(); });
  const ivs = ivList();
  const pick = uiSelect({ id: "iv-pick", label: t("Interview"), value: IV.cur, menuWidth: 340, search: ivs.length > 6, cls: "iv-pick",
    options: ivs.map((x) => ({ value: x.id, label: ivName(x),
      desc: ivIsGeneral(x) ? t("No particular application") : x.info && x.info.next ? t("Next: {what}, {when}", { what: evTitle(x.info.next), when: ivWhen(x.info.next.at) }) : "",
      hint: String(ivCount(x.questions) || "") })),
    onChange: (v) => { ivFlushAll(); ivPick(v); paintInterview(); renderWsTools(); } });
  const have = new Set(ivs.map((x) => x.app).filter(Boolean));
  const apps = ((H.data && H.data.applications) || []).filter((a) => !have.has(a.id));
  const order = (a) => ({ interview: 0, assessment: 1, applied: 2, offer: 3, saved: 4 }[a.status] ?? 5);
  const add = uiSelect({ id: "iv-new", label: t("Prepare for an application"), value: null, search: true, menuWidth: 360, cls: "iv-new",
    placeholder: t("Prepare for an application"), emptyText: apps.length ? t("Nothing matches") : t("Every application has its interview already"),
    options: [...apps].sort((a, b) => order(a) - order(b)).map((a) => ({ value: a.id, label: `${(huntCompany(a.company) || {}).name || a.company} / ${a.role}`, hint: huntState(a.status) })),
    onChange: (v) => { const a = apps.find((x) => x.id === v); if (a) prepareInterview(a); } });
  const iv = ivCur();
  el.replaceChildren(pick.el, add.el,
    iv && !ivIsGeneral(iv) ? h("button", { class: "btn icon ghost", id: "iv-more", title: t("More"), "aria-label": t("More"), onclick: (e) => openMenu(e.currentTarget, [
      !(iv.info || {}).gone && { label: t("Open the application"), icon: "briefcase", onClick: () => { setWorkspace("fill"); openHunt("app", iv.app); } },
      { label: t("Delete this interview"), icon: "trash", danger: true, onClick: () => ivDelete(iv) }], { align: "end" }) }, icon("more")) : "",
    h("span", { class: "spacer" }));
}

async function ivDelete(iv) {
  const n = ivCount(iv.questions);
  const ok = await modal({ title: t("Delete the interview “{name}”?", { name: ivName(iv) }),
    message: t("Its {n} questions go with it. The questions on your resume's entries stay.", { n }), ok: t("Delete"), danger: true });
  if (!ok) return;
  try { IV.data = await api("DELETE", `/api/interviews/${encodeURIComponent(iv.id)}`); } catch (e) { toast(e.message); return; }
  ivPick(IV.data.general);
  paintInterview();
  renderWsTools();
}

// the chat's line about the screen: which interview, and which question is open
function interviewLine() {
  const iv = ivCur();
  if (!iv) return t("Interview preparation");
  const where = ivIsGeneral(iv) ? t("the general interview preparation") : t("the interview preparation for {job}", { job: ivName(iv) });
  const q = IV.sel && ivAt(IV.sel.src, IV.sel.path);
  return q && (q.q || "").trim() ? t("{where}, at the question “{question}”", { where, question: q.q.trim().slice(0, 120) }) : where;
}

function interviewWelcome() {
  const iv = ivCur();
  const suggest = [
    t("Run a mock interview with me: one question at a time, and follow up on my answers"),
    iv && !ivIsGeneral(iv) ? t("What is this role most likely to test, and where am I weakest?") : t("Which of my experiences are interviewers most likely to drill into?"),
  ];
  return h("div", { class: "chat-welcome" },
    h("div", { class: "t" }, t("{agent}, as your interviewer", { agent: agentOf().short })),
    h("div", null, !ui.chat.available ? missingAgentText()
      : t("It predicts the questions with answers built from your resume, answers or follows up on any one, and runs a mock interview with you here.")),
    ui.chat.available && h("div", { class: "suggest" }, suggest.map((s) => h("button", { onclick: () => sendChat(s) }, s))));
}
