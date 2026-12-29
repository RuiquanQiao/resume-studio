// The Interviews workspace (docs/INTERVIEW.md): one interview per application of the tracker, plus the general
// preparation. The middle column has three tabs: the question bank (by category, the questions about each resume entry
// among them, grouped by the resume's sections), the mock interviews the AI ran in the chat, and the reviews of the
// real rounds. The right column is what is picked there: a question (its answer, how ready the user is, what it rests
// on, the follow-ups) or a record. An entry's questions stay on the entry (resume.yaml), so every application it goes
// out with shares them; the rest are the interview's own (interview/store.py).
"use strict";

const IV = {
  data: null,          // GET /api/interviews: {interviews: [{id, app, questions, sessions, info}], cats, general}
  cur: null,           // the interview open (kept per window: store "iv-cur"); read once the page's scripts are in
  tab: null,           // bank | mock | review (store "iv-tab")
  sel: null,           // the question open on the right: {src: "iv" | <entry id>, path: [2, 0]}
  rec: null,           // the record open on the right (mock and review tabs): its id
  filter: "all",       // all | todo | weak | ready
  hidden: null,        // answers hidden to practise, each opening on its own (store "iv-hidden")
  seen: new Set(),     // answers opened while hidden
  focus: null,         // an entry to bring into view once painted (opened from the resume)
  instr: "",           // the optional focus typed before Predict
  pending: new Map(),  // "src|path|field" -> text typed and not saved yet
  timers: new Map(),
  mockCfg: { count: 8, scope: "todo" },
  mock: undefined,     // a mock interview going on in the chat: {iid, before, chat}; read with ivInit
  recTimer: null,      // a record's edit, saved a moment after the last keystroke
  recEdit: null,       // the record last edited, {iid, rec}
  recSaving: 0,        // saves of a record on their way
  recSeq: 0,           // counts a record's edits and saves
  recDirty: new Map(), // records with edits still to be saved (or refused): id -> {iid, rec}
  saving: new Map(),   // question fields on their way: the same keys as pending
  retry: null,         // asks again a while after a save was refused
  error: "",           // why the interviews could not be loaded, while there are none to show
};
const IV_ORDER = ["intro", "entry", "tech", "behavior", "company", "reverse"];
const ivCatName = (c) => ({ intro: t("Self-introduction"), entry: t("Your experience"), tech: t("Technical fundamentals"),
  behavior: t("Behavioural questions"), company: t("The company and the role"), reverse: t("Your questions for them") }[c] || c);
const ivCatHint = (c) => ({ intro: ivCur() && ivCur().app ? t("The one-minute and three-minute versions, built for this role") : t("The one-minute and three-minute versions"),
  entry: t("What the interviewer will drill into on each entry of the resume; shared by every application it goes out with"),
  tech: t("The fundamentals the role and your skills invite"), behavior: t("Teamwork, conflict, failure, pressure; answered in STAR order"),
  company: t("Why this company, why this role, what you know of their business"), reverse: t("What you ask at the end") }[c] || "");
const ivStatusName = (s) => ({ todo: t("Not prepared"), weak: t("Needs work"), ready: t("Prepared") }[s] || s);
const ivStatus = (q) => (q && q.status) || "todo";
const ivWentName = (w) => ({ good: t("Went well"), ok: t("Went all right"), poor: t("Went badly") }[w] || w);
// the order the picker lists applications in: the ones being interviewed first
const IV_APP_ORDER = ["interview", "assessment", "applied", "saved", "offer", "hired", "rejected", "withdrawn", "closed"];

// what this window remembers, read when first needed (web/app.js's store() loads after this file)
function ivInit() {
  if (IV.cur === null) IV.cur = store("iv-cur") || "G";
  if (IV.hidden === null) IV.hidden = store("iv-hidden") === "1";
  if (IV.tab === null) IV.tab = store("iv-tab") || "bank";
  if (IV.mock === undefined) { try { IV.mock = JSON.parse(store(ivMockKey()) || "null"); } catch (_) { IV.mock = null; } }
}
// the mock interview going on outlives a reload (its chat does): kept per data file
const ivMockKey = () => "iv-mock:" + (S ? S.data_path : "");
function ivSetMock(m) { IV.mock = m; store(ivMockKey(), m ? JSON.stringify(m) : null); }
// its chat was deleted: nothing left to end or score
const ivMockGoing = (iv) => !!IV.mock && IV.mock.iid === iv.id
  && (!IV.mock.chat || !ui.started || ui.chat.list.some((c) => c.id === IV.mock.chat));

// A record being edited stays the one on screen until what was typed is saved: an answer asked for before the save
// had the old text, and a question just added vanished from the page and from the save after it (CI, 2026-12-22).
// `n`: the record edits counted when the answer was asked for.
function ivTake(data, n = IV.recSeq) {
  const all = new Map(IV.recDirty);
  if (IV.recEdit && (IV.recSaving || IV.recSeq !== n)) all.set(IV.recEdit.rec.id, IV.recEdit);
  for (const mine of all.values()) {
    const iv = data.interviews.find((x) => x.id === mine.iid);
    const i = iv ? (iv.sessions || []).findIndex((x) => x.id === mine.rec.id) : -1;
    if (i >= 0) {
      const { round, at, notes, items } = mine.rec;
      iv.sessions[i] = Object.assign(mine.rec, iv.sessions[i], { round, at, notes, items });
    }
  }
  IV.data = data;
}

// one request at a time, asked again when something changed meanwhile (as refresh() in app.js)
function loadInterviews() {
  if (IV.loadingAll) { IV.loadAgain = true; return IV.loadingAll; }
  IV.loadingAll = (async () => {
    do { IV.loadAgain = false; await loadInterviewsOnce(); } while (IV.loadAgain);
  })().finally(() => { IV.loadingAll = null; });
  return IV.loadingAll;
}
async function loadInterviewsOnce() {
  ivInit();
  const n = IV.recSeq;
  let data;
  try { data = await api("GET", "/api/interviews"); } catch (e) { IV.error = e.message; if (!IV.data) paintInterview(); return; }
  IV.error = "";
  ivTake(data, n);
  if (!ivList().some((x) => x.id === IV.cur)) IV.cur = IV.data.general;
  // a mock interview recorded by the AI: its record opens by itself
  if (IV.mock) {
    const iv = ivList().find((x) => x.id === IV.mock.iid);
    const mocks = iv ? ivRecords(iv, "mock") : [];
    if (mocks.length > IV.mock.before) {
      ivSetMock(null);
      if (iv.id === IV.cur && IV.tab === "mock") IV.rec = mocks[0].id;
    }
  }
  if (W.ws === "fill" && typeof paintHunt === "function" && H.data) paintHunt();   // the applications' preparation column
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
const ivOfApp = (appId) => ivList().find((x) => x.app === appId) || null;
const ivRecords = (iv, kind) => (iv.sessions || []).filter((x) => x.kind === kind).sort((a, b) => String(b.at).localeCompare(String(a.at)));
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

// how much an interviewer drills into a section: work and projects most, awards less, education least (2026-12-15:
// "有几个人会盯着教育经历问啊")
const IV_EDU = /educat|教育|学历|學歷|学歴|학력|ausbildung|studium|formation|educación|formación/i;
const IV_AWARD = /award|honou?r|获奖|荣誉|榮譽|受賞|수상|auszeichnung|prix|distinci|premio/i;
function ivSectionKind(sec) {
  if (!sec) return "work";
  const name = `${sec.id} ${display(sec.title) || ""}`;
  return sec.id === "education" || IV_EDU.test(name) ? "edu" : sec.id === "awards" || IV_AWARD.test(name) ? "award" : "work";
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
// a bank question as a record's `ref` names it: "3.0" in the interview, "EXP-002/1" on an entry
const ivRef = (src, path) => (src === "iv" ? path.join(".") : `${src}/${path.join(".")}`);
function ivFromRef(ref) {
  const m = /^(?:(.+)\/)?(\d+(?:\.\d+)*)$/.exec(String(ref || "").trim());
  if (!m) return null;
  const src = m[1] || "iv", path = m[2].split(".").map(Number);
  return ivAt(src, path) ? { src, path } : null;
}

// ---------------------------------------------------------------- saving
// an interview's own questions are told apart by it; an entry's are the same in every interview
const ivKey = (src, path, field, iid = IV.cur) => `${src === "iv" ? iid : ""}|${src}|${path.join(".")}|${field}`;
function ivVal(src, path, field, q) {
  const k = ivKey(src, path, field);
  return IV.pending.has(k) ? IV.pending.get(k) : (q && q[field]) || "";
}
const ivUrl = (src, iid = IV.cur) => (src === "iv" ? `/api/interviews/${encodeURIComponent(iid)}/questions` : `/api/entries/${encodeURIComponent(src)}/questions`);

// what is typed shows at once and is saved a moment later, one field at a time (never the whole list), so what the
// AI or the resume editor changes meanwhile stays
function ivType(src, path, field, value) {
  const k = ivKey(src, path, field);
  IV.pending.set(k, value);
  const q = ivAt(src, path);
  if (q) q[field] = value;
  setSaveStatus(t("Unsaved"));
  clearTimeout(IV.timers.get(k));
  IV.timers.set(k, setTimeout(() => ivFlush(k), 500));
}
// The text leaves `pending` only once it is saved: refused, it stays on screen and is sent again (ivRefused).
function ivFlush(k) {
  clearTimeout(IV.timers.get(k));
  IV.timers.delete(k);
  if (!IV.pending.has(k)) return IV.saving.get(k);
  if (IV.saving.has(k) && !leaving) return IV.saving.get(k).then(() => ivFlush(k));   // in order: the older text never lands last
  const [iid, src, p, field] = k.split("|"), value = IV.pending.get(k);
  setSaveStatus(t("Saving…"));
  const put = api("PUT", ivUrl(src, iid), { path: p.split(".").map(Number), [field]: value }).then(() => {
    if (IV.pending.get(k) === value) IV.pending.delete(k);
    ivSaved();
  }, (e) => {
    // the question itself is gone (deleted elsewhere): there is nowhere to save it
    if (e.status === 404) IV.pending.delete(k);
    ivRefused(e, e.status === 404);
  }).finally(() => IV.saving.delete(k));
  IV.saving.set(k, put);
  return put;
}
async function ivFlushAll() {
  const all = [...new Set([...IV.pending.keys(), ...IV.saving.keys()])].map((k) => ivFlush(k));
  if (leaving) ivRecFlush();   // the page goes before anything can be waited for
  await Promise.all(all);
  await ivRecFlush();
}
const ivUnsaved = () => IV.pending.size + IV.recDirty.size > 0;
function ivSaved() {
  if (ivUnsaved()) return;
  IV.refused = false;
  setSaveStatus(t("Saved"));
}
// said once, then tried again every few seconds until it is taken
function ivRefused(e, gone = false) {
  IV.why = e.message;
  setSaveStatus(e.message, true);
  if (!IV.refused || gone) toast(e.message);
  if (!ivUnsaved()) return;
  IV.refused = true;
  clearTimeout(IV.retry);
  IV.retry = setTimeout(ivFlushAll, 5000);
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
const ivAdd = (src, o, ev) => once("iv-add", () => ivAddNow(src, o), ev);
async function ivAddNow(src, { cat = null, path = null } = {}) {
  await ivFlushAll();
  let r;
  try { r = await api("POST", ivUrl(src), { cat, q: "", path }); } catch (e) { toast(e.message); return; }
  if (src === "iv") ivTake(r);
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
  const ok = await modal({ title: n ? t("Delete this question and its {n} follow-up?", { n }, "Delete this question and its {n} follow-ups?") : t("Delete this question?"), ok: t("Delete"), danger: true });
  if (!ok) return;
  await ivFlushAll();
  if (ivUnsaved()) { toast(IV.why); return; }   // what is typed is not saved yet, and names its question by its place, which this moves
  let r;
  try { r = await api("POST", ivUrl(src) + "/remove", { path }); } catch (e) { toast(e.message); return; }
  IV.recEdit = null;   // the records' links moved with the questions: they are read anew
  if (src === "iv") ivTake(r);
  else { applyState(r); syncEditor(); scheduleRender(); loadInterviews(); }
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

// a mock interview: the AI interviews in the chat, one question at a time; the record appears when it is scored
const ivMockStart = () => once("iv-mock", ivMockStartNow);
async function ivMockStartNow() {
  const iv = ivCur();
  if (!iv) return;
  await ivFlushAll();
  ivSetMock({ iid: iv.id, before: ivRecords(iv, "mock").length });
  IV.rec = null;
  paintInterview();
  try {
    await sendChat("", { action: "iv_mock", interviewId: iv.id, fresh: true, extra: { count: IV.mockCfg.count, scope: IV.mockCfg.scope } });
    if (IV.mock) ivSetMock({ ...IV.mock, chat: ui.chat.id });
  } catch (e) { ivSetMock(null); paintInterview(); toast(e.message); }
}
function ivMockEnd() {
  const iv = ivCur();
  if (!iv) return;
  const before = IV.mock && IV.mock.iid === iv.id ? IV.mock.before : ivRecords(iv, "mock").length;
  const check = async () => {
    await loadInterviews();
    const now = ivList().find((x) => x.id === iv.id);
    const mocks = now ? ivRecords(now, "mock") : [];
    if (mocks.length > before) { ivSetMock(null); IV.rec = mocks[0].id; paintInterview(); return { ok: true, say: t("The mock interview is scored and recorded") }; }
    return { ok: false, say: t("The mock interview is not recorded yet; see the chat"), again: t("The mock interview is not recorded yet: score my answers and record it as asked.") };
  };
  const chat = IV.mock && IV.mock.iid === iv.id && IV.mock.chat;   // where it is held, whichever chat is open now
  aiRun("ivmock:" + iv.id, async () => { if (chat && ui.chat.id !== chat) await openChat(chat); return sendChat(t("Please end the mock interview now: score my answers and record it."), { interviewId: iv.id }); }, check);
}
function ivMockCancel() { ivSetMock(null); paintInterview(); }

// the AI's pass over the review of a real round: feedback on each question, the bank tagged
async function ivReviewAsk(rec) {
  const iv = ivCur();
  await ivFlushAll();
  const had = (r) => (r ? (r.items || []).filter((x) => x.feedback).length + (r.summary ? 1 : 0) + (r.items || []).length : 0);
  const before = had(rec);
  const check = async () => {
    await Promise.all([loadInterviews(), refresh()]);
    const now = ((ivList().find((x) => x.id === iv.id) || {}).sessions || []).find((x) => x.id === rec.id);
    return had(now) > before ? { ok: true, say: t("The review is done") }
      : { ok: false, say: t("The review is not in the record yet; see the chat"), again: t("The review is not in the record yet: write it as asked.") };
  };
  aiRun("ivrev:" + rec.id, () => sendChat("", { action: "iv_review", interviewId: iv.id, fresh: true, extra: { session_id: rec.id } }), check);
}

// ---------------------------------------------------------------- records: mock interviews and real rounds
function ivRecord(id) { const iv = ivCur(); return iv ? (iv.sessions || []).find((x) => x.id === id) || null : null; }

// the user's edits to a record: kept on the record at once, saved a moment after the last one
function ivRecEdit(rec, fn, { repaint = false } = {}) {
  fn(rec);
  IV.recEdit = { iid: IV.cur, rec };
  IV.recDirty.set(rec.id, IV.recEdit);
  IV.recSeq += 1;
  setSaveStatus(t("Unsaved"));
  clearTimeout(IV.recTimer);
  IV.recTimer = setTimeout(ivRecFlush, 600);
  if (repaint) paintInterview();
}
function ivRecFlush() {
  clearTimeout(IV.recTimer);
  if (IV.recPut && !leaving) return IV.recPut.then(ivRecFlush);   // in order, as ivFlush
  if (!IV.recDirty.size) return Promise.resolve();
  const all = [...IV.recDirty.values()];
  IV.recDirty.clear();
  IV.recSaving += 1;
  setSaveStatus(t("Saving…"));
  let failed = false;
  IV.recPut = Promise.all(all.map((d) => {
    const r = d.rec;
    return api("PUT", `/api/interviews/${encodeURIComponent(d.iid)}/sessions/${encodeURIComponent(r.id)}`,
      { round: r.round || "", at: r.at || "", notes: r.notes || "", items: r.items || [] }).catch((e) => {
      failed = true;
      if (e.status !== 404 && !IV.recDirty.has(r.id)) IV.recDirty.set(r.id, d);   // 404: the record was deleted elsewhere
      ivRefused(e, e.status === 404);
    });
  })).then(() => {
    IV.recSaving -= 1;
    IV.recSeq += 1;
    IV.recPut = null;
    if (!failed) ivSaved();
  });
  return IV.recPut;
}

// a real round's review: the booked round's record, made the first time it is opened
const ivOpenRound = (round, ev) => once("iv-round", () => ivOpenRoundNow(round), ev);
async function ivOpenRoundNow(round) {
  const iv = ivCur();
  const hit = round && ivRoundRecord(iv, round);
  if (hit) { IV.rec = hit.id; paintInterview(); return; }
  await ivFlushAll();
  let r;
  try {
    r = await api("POST", `/api/interviews/${encodeURIComponent(iv.id)}/sessions`,
      { kind: "real", round: round ? evTitle(round) : "", at: round ? round.at : today() });
  } catch (e) { toast(e.message); return; }
  ivTake(r);
  IV.rec = r.session;
  paintInterview();
  if (!round) setTimeout(() => { const el = $(".iv-detail .iv-rec-round"); if (el) el.focus(); }, 0);
}
// a booked round's review: the record of the same day. Its name is in the language it was written in, so it counts only
// where the day has several rounds: then the time tells them apart, and the name two of one time or one put off
function ivRoundRecord(iv, r) {
  const at = (x) => String(x.at || "").replace(" ", "T").slice(0, 16), day = (x) => at(x).slice(0, 10);
  const recs = ivRecords(iv, "real").filter((x) => day(x) === day(r));
  const others = ((iv.info && iv.info.rounds) || []).filter((x) => day(x) === day(r) && !(at(x) === at(r) && evTitle(x) === evTitle(r)));
  if (!others.length) return recs[0];
  const named = (x) => x.round === evTitle(r);
  return recs.find((x) => at(x) === at(r) && named(x))
    || (!others.some((o) => at(o) === at(r)) && recs.find((x) => at(x) === at(r)))
    || recs.find((x) => named(x) && !others.some((o) => at(o) === at(x)));
}

async function ivRecDelete(rec) {
  const ok = await modal({ title: rec.kind === "mock" ? t("Delete this mock interview's record?") : t("Delete the review of “{round}”?", { round: rec.round || t("this round") }),
    ok: t("Delete"), danger: true });
  if (!ok) return;
  IV.recDirty.delete(rec.id);
  try { IV.data = await api("DELETE", `/api/interviews/${encodeURIComponent(IV.cur)}/sessions/${encodeURIComponent(rec.id)}`); }
  catch (e) { toast(e.message); return; }
  IV.rec = null;
  paintInterview();
}

// a question of a real round's review: asked first, as in the bank, unless nothing is written in it
async function ivItemRemove(rec, it) {
  if ([it.q, it.a, it.feedback].some((x) => (x || "").trim())
    && !(await modal({ title: t("Delete this question?"), ok: t("Delete"), danger: true }))) return;
  const now = ivRecord(rec.id) || rec;   // drawn anew while it was asked
  const i = now.items.indexOf(it) >= 0 ? now.items.indexOf(it) : now.items.findIndex((x) => x.q === it.q && x.a === it.a);
  if (i >= 0) ivRecEdit(now, (r) => { r.items.splice(i, 1); }, { repaint: true });
}

// a question asked in a real round, into the bank: tagged with the round, linked from the record
async function ivItemToBank(rec, i, cat) {
  const it = rec.items[i];
  await ivFlushAll();
  let r;
  try { r = await api("POST", ivUrl("iv"), { cat, q: it.q || "", a: it.a || "", asked: rec.round ? [rec.round] : [] }); } catch (e) { toast(e.message); return; }
  ivTake(r);
  const now = ivRecord(rec.id);
  if (!now) return;
  ivRecEdit(now, (x) => { x.items[i].ref = String(ivCur().questions.length - 1); }, { repaint: true });
  toast(t("Added to the question bank under “{cat}”", { cat: ivCatName(cat) }));
}

// ---------------------------------------------------------------- opening it from elsewhere
// Applying: an application's interview, made the first time
async function ivOpenApp(appId) {
  const have = ivOfApp(appId);
  if (have) return have.id;
  let r;
  try { r = await api("POST", "/api/interviews", { app: appId }); } catch (e) { toast(e.message); return null; }
  ivTake(r);
  return r.id;
}
async function prepareInterview(a) {
  const id = await ivOpenApp(a.id);
  if (!id) return;
  ivPick(id);
  setWorkspace("interview");
}

// Resume: an entry's questions, in the interview open (the general one when that one doesn't take the entry)
function openEntryInterview(eid) {
  const iv = ivCur();
  if (iv && !ivEntries(iv).some((e) => e.id === eid)) ivPick(IV.data ? IV.data.general : "G");
  IV.focus = eid;
  IV.tab = "bank";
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
  IV.rec = null;
  IV.seen.clear();
  const iv = ivList().find((x) => x.id === id);
  if (IV.tab === "review" && ivIsGeneral(iv)) ivSetTab("bank");
}
function ivSetTab(tab) {
  IV.tab = tab;
  store("iv-tab", tab);
}

// the interviews, loaded once for a screen that shows them (Applying's column)
function ivEnsure() {
  if (IV.data || IV.loading) return;
  IV.loading = true;
  loadInterviews().finally(() => { IV.loading = false; });
}

// the Applying table's column: how far its interview's preparation is, and the way there
function ivPrepCell(a) {
  const iv = IV.data && ivOfApp(a.id);
  const items = iv ? ivItems(iv) : [];
  if (items.length) {
    const ready = items.filter((x) => ivStatus(x.q) === "ready").length;
    return h("button", { type: "button", class: "iv-prep", onclick: (e) => { e.stopPropagation(); prepareInterview(a); } },
      h("span", { class: "iv-prep-bar" }, h("span", { style: `width:${(100 * ready) / items.length}%` })),
      h("span", null, t("{n} of {all} prepared", { n: ready, all: items.length })));
  }
  if (!["applied", "assessment", "interview"].includes(a.status)) return "";
  return h("button", { type: "button", class: "iv-prep none", onclick: (e) => { e.stopPropagation(); prepareInterview(a); } }, icon("chat"), t("Prepare"));
}
// the application's page: its interview, with how far it is
function ivAppButton(a) {
  ivEnsure();
  const iv = IV.data && ivOfApp(a.id);
  const items = iv ? ivItems(iv) : [];
  const ready = items.filter((x) => ivStatus(x.q) === "ready").length;
  return h("button", { class: "btn", id: "app-interview", title: t("The questions this interview will ask, and your answers, in Interviews"),
    onclick: () => prepareInterview(a) }, icon("chat"), items.length ? t("Interview preparation: {n} of {all} prepared", { n: ready, all: items.length }) : t("Prepare for the interview"));
}
function ivPrepValue(a) {
  const iv = IV.data && ivOfApp(a.id);
  if (!iv) return -1;
  const items = ivItems(iv);
  return items.length ? items.filter((x) => ivStatus(x.q) === "ready").length / items.length : 0;
}

// ---------------------------------------------------------------- the page
function paintInterview() {
  ivInit();
  const el = $("#interviewspace");
  if (!el || W.ws !== "interview") return;
  if (!IV.data && IV.error) {
    el.replaceChildren(h("div", { class: "iv-loading" }, loadFailed(IV.error, () => { IV.error = ""; paintInterview(); loadInterviews(); }, t("The interviews could not be loaded"))));
    return;
  }
  if (!IV.data || !S) {
    el.replaceChildren(h("div", { class: "iv-loading" }, h("p", { class: "muted" }, t("Loading…"))));
    return;
  }
  if (IV.tab === "review" && ivIsGeneral(ivCur())) IV.tab = "bank";
  const keep = (sel) => { const x = el.querySelector(sel); return x ? x.scrollTop : 0; };
  const listTop = keep(".iv-list"), detailTop = keep(".iv-detail");
  const at = JSON.stringify([IV.cur, IV.tab, IV.tab === "bank" ? IV.sel : IV.rec]);
  const same = el.dataset.sel === at;
  repaintKeeping(el, () => {
    const folds = openFolds(el);
    el.replaceChildren(ivListPane(), ivGutter(), IV.tab === "bank" ? ivDetailPane() : ivRecordPane());
    reopenFolds(el, folds);
  });
  el.dataset.sel = at;
  if (!same) renderComposerState();   // the chat's line says which interview and question are open
  el.style.setProperty("--iv-list", (Number(store("iv-list-w")) || 400) + "px");
  const list = el.querySelector(".iv-list"), detail = el.querySelector(".iv-detail");
  if (list) list.scrollTop = listTop;
  if (detail && same) detail.scrollTop = detailTop;
  if (IV.focus) {
    const g = el.querySelector(`.iv-entry[data-entry='${CSS.escape(IV.focus)}']`);
    if (g) {
      const fold = g.closest("details");
      if (fold) fold.open = true;
      g.scrollIntoView({ block: "start" }); g.classList.add("flash"); setTimeout(() => g.classList.remove("flash"), 1600);
    }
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

// ---- the middle column: the interview, its tabs, and the tab's list
function ivListPane() {
  const iv = ivCur();
  const i = iv.info || {};
  const all = ivItems(iv);
  const ready = all.filter((x) => ivStatus(x.q) === "ready").length, weak = all.filter((x) => ivStatus(x.q) === "weak").length;
  const nxt = i.next;
  const meta = [
    !ivIsGeneral(iv) && !i.gone && i.status && hChip(i.status),
    nxt && h("span", { class: "iv-next" }, icon("calendar"), t("Next: {what}, {when}", { what: evTitle(nxt), when: ivWhen(nxt.at) })),
    !ivIsGeneral(iv) && !i.gone && h("button", { class: "btn sm ghost iv-app-link", onclick: () => { setWorkspace("fill"); openHunt("app", iv.app); } }, icon("briefcase"), t("Open the application")),
  ].filter(Boolean);
  const head = h("div", { class: "iv-head" },
    h("h1", { class: "iv-title" }, ivName(iv)),
    ivIsGeneral(iv) ? h("p", { class: "iv-sub" }, t("Questions that come up in most interviews, prepared from your resume as a whole."))
      : i.gone ? h("p", { class: "iv-sub warn" }, t("Its application was deleted from Applying; the questions stay."))
        : meta.length ? h("div", { class: "iv-meta" }, meta) : null,
    all.length > 0 && h("div", { class: "iv-progress", role: "img", "aria-label": t("{n} of {all} prepared", { n: ready, all: all.length }) },
      h("div", { class: "iv-bar" }, h("span", { class: "ready", style: `width:${(100 * ready) / all.length}%` }),
        h("span", { class: "weak", style: `width:${(100 * weak) / all.length}%` })),
      h("span", { class: "iv-pct" }, t("{n} of {all} prepared", { n: ready, all: all.length }))));
  const tabs = [["bank", t("Question bank"), all.length], ["mock", t("Mock interviews"), ivRecords(iv, "mock").length],
    !ivIsGeneral(iv) && ["review", t("Reviews"), ivRecords(iv, "real").length]].filter(Boolean);
  const bar = h("div", { class: "hunt-tabs iv-tabs", role: "tablist", "aria-label": t("Interview preparation") }, tabs.map(([id, label, n]) =>
    h("button", { type: "button", role: "tab", class: "hunt-tab" + (IV.tab === id ? " on" : ""), "data-tab": id, "aria-selected": String(IV.tab === id),
      onclick: () => { ivFlushAll(); ivSetTab(id); paintInterview(); } }, h("span", { class: "lbl" }, label), n ? h("span", { class: "n" }, n) : null)));
  const body = IV.tab === "mock" ? ivMockList(iv) : IV.tab === "review" ? ivReviewList(iv) : ivBankList(iv, all);
  return h("div", { class: "iv-list" }, head, bar, body);
}

const ivWhen = (at) => { const d = new Date(String(at).length > 10 ? String(at).replace(" ", "T") : at + "T00:00"); return isNaN(d) ? at : d.toLocaleString(LOCALE, String(at).length > 10 ? { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" } : { month: "short", day: "numeric" }); };

// every question in the bank, in the order shown
function ivItems(iv) {
  const out = [];
  iv.questions.forEach((q, i) => out.push({ src: "iv", path: [i], q }));
  for (const e of ivEntries(iv)) (e.interview || []).forEach((q, i) => out.push({ src: e.id, path: [i], q }));
  return out;
}
const ivShown = (q) => IV.filter === "all" || ivStatus(q) === IV.filter;

function ivBankList(iv, all) {
  const counts = { all: all.length, todo: 0, weak: 0, ready: 0 };
  for (const x of all) counts[ivStatus(x.q)]++;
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
  return h("div", { class: "iv-bank" }, predict, all.length > 0 && bar,
    groups.length ? groups : h("p", { class: "muted iv-none" }, t("No question is marked “{status}”.", { status: ivStatusName(IV.filter) })));
}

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
    ivGroupHead(ivCatName(cat), mine.length ? "" : ivCatHint(cat), mine.map((x) => x.q), (ev) => ivAdd("iv", { cat }, ev)),
    shown.length > 0 && h("div", { class: "iv-qs" }, shown.map((x) => ivRow("iv", x.path, x.q))));
}

// the entries by the resume's sections: work and projects first, awards then education last and folded while they
// have no questions, since interviewers seldom drill into them
function ivEntryGroup(iv) {
  const es = ivEntries(iv);
  const bySec = new Map();
  for (const e of es) { if (!bySec.has(e.section)) bySec.set(e.section, []); bySec.get(e.section).push(e); }
  const order = { work: 0, award: 1, edu: 2 };
  const secs = [...bySec.keys()].map((id) => ({ id, sec: sectionById(id), at: sections().findIndex((s) => s.id === id) }))
    .sort((a, b) => order[ivSectionKind(a.sec)] - order[ivSectionKind(b.sec)] || a.at - b.at);
  const parts = secs.map(({ id, sec }) => {
    const rows = bySec.get(id).map((e) => ivEntryRow(e)).filter(Boolean);
    if (IV.filter !== "all" && !rows.length) return null;
    const kind = ivSectionKind(sec);
    const n = bySec.get(id).reduce((k, e) => k + (e.interview || []).length, 0);
    const name = (sec && display(sec.title)) || id || t("Other entries");
    const head = [h("span", { class: "iv-sname" }, name), n > 0 && h("span", { class: "iv-gcount" }, String(n))];
    if (kind === "work") return h("div", { class: "iv-sec", "data-sec": id }, h("div", { class: "iv-shead" }, head), rows);
    return h("details", { class: "iv-sec folded", "data-sec": id, "data-fold": "iv-sec-" + id, open: n > 0 || IV.filter !== "all" },
      h("summary", { class: "iv-shead" }, icon("chevRight"), head,
        h("span", { class: "iv-shint" }, kind === "edu" ? t("Seldom drilled into: the courses, the thesis and the grades") : t("Asked about now and then"))),
      rows);
  }).filter(Boolean);
  if (IV.filter !== "all" && !parts.length) return null;
  return h("section", { class: "iv-group", "data-cat": "entry" },
    ivGroupHead(ivCatName("entry"), es.some((e) => (e.interview || []).length) ? "" : ivCatHint("entry"), [], null),
    es.length ? parts : h("p", { class: "muted iv-ghint" }, t("The resume has no entries yet.")));
}

function ivEntryRow(e) {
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
      h("button", { class: "btn icon sm ghost iv-add", title: t("Add a question"), "aria-label": t("Add a question"), onclick: (ev) => ivAdd(e.id, {}, ev) }, icon("plus"))),
    shown.length > 0 && h("div", { class: "iv-qs" }, shown.map((x) => ivRow(e.id, x.path, x.q))));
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
  (q.asked || []).length > 0 && h("span", { class: "iv-asked", title: t("Asked in: {rounds}", { rounds: listOf(q.asked) }) }, t("Asked")),
  n > 0 && h("span", { class: "iv-fn", title: t("{n} follow-up", { n }, "{n} follow-ups") }, `+${n}`));
}

// ---- the mock tab: start one, and the ones recorded
function ivMockList(iv) {
  const recs = ivRecords(iv, "mock");
  const going = ivMockGoing(iv);
  const start = going
    ? h("div", { class: "iv-mock-card going" },
      h("div", { class: "iv-mock-t" }, h("span", { class: "iv-live", "aria-hidden": "true" }), t("The mock interview is under way in the chat on the left")),
      h("p", null, t("Answer each question there as you would aloud. When you have had enough, end it: the AI scores every answer and records it here.")),
      h("div", { class: "iv-mock-acts" },
        h("button", { class: "btn primary iv-mock-end", "data-ai": "ivmock:" + iv.id, onclick: ivMockEnd }, icon("check"), t("End and score")),
        h("button", { class: "btn ghost", onclick: ivMockCancel }, t("Leave it unscored"))))
    : h("div", { class: "iv-mock-card" },
      h("div", { class: "iv-mock-t" }, t("Mock interview")),
      h("p", null, t("The AI interviews you in the chat on the left: one question at a time, following up on what you say, then scores each answer against your prepared one and records it here.")),
      h("div", { class: "iv-mock-opts" },
        h("span", { class: "iv-label" }, t("Questions")),
        uiSeg([5, 8, 12].map((n) => ({ value: n, label: String(n) })), IV.mockCfg.count, (v) => { IV.mockCfg.count = v; }, { cls: "sm iv-mock-n", label: t("Questions") }),
        h("span", { class: "iv-label" }, t("From")),
        uiSeg([["todo", t("Not yet prepared")], ["all", t("The whole bank")], ["new", t("New questions")]].map(([value, label]) => ({ value, label })),
          IV.mockCfg.scope, (v) => { IV.mockCfg.scope = v; }, { cls: "sm iv-mock-scope", label: t("From") })),
      h("button", { class: "btn primary iv-mock-start", disabled: !ui.chat.available, title: ui.chat.available ? null : missingAgentText(), onclick: ivMockStart },
        icon("chat"), t("Start a mock interview")));
  return h("div", { class: "iv-recs" }, start,
    recs.length ? h("div", { class: "iv-rec-list" }, h("h2", { class: "iv-rec-h" }, t("Past mock interviews")), recs.map((r) => ivRecRow(r)))
      : h("p", { class: "muted iv-ghint" }, t("No mock interview is recorded yet.")));
}

function ivRecRow(r, extra = null) {
  const on = IV.rec === r.id;
  const n = (r.items || []).length;
  const avg = n && r.items.some((x) => x.score) ? r.items.reduce((k, x) => k + (x.score || 0), 0) / r.items.filter((x) => x.score).length : null;
  return h("button", { type: "button", class: "iv-rec" + (on ? " on" : ""), "data-rec": r.id, onclick: () => { ivFlushAll(); IV.rec = r.id; paintInterview(); } },
    r.kind === "mock" ? h("span", { class: "iv-score" + ivScoreCls(r.score) }, r.score != null ? String(r.score) : "–")
      : h("span", { class: "iv-rec-ic" }, icon("history")),
    h("span", { class: "iv-rec-main" },
      h("span", { class: "iv-rec-t" }, r.kind === "mock" ? ivWhen(r.at) : r.round || t("A round")),
      h("span", { class: "iv-rec-d" }, [r.kind === "real" ? ivWhen(r.at) : "", t("{n} question", { n }, "{n} questions"),
        avg != null ? t("average {n} of 5", { n: avg.toFixed(1) }) : ""].filter(Boolean).join(" · "))),
    extra);
}
const ivScoreCls = (s) => (s == null ? " none" : s >= 80 ? " hi" : s < 60 ? " lo" : "");

// ---- the review tab: the application's rounds, each with its review
function ivReviewList(iv) {
  const rounds = (iv.info && iv.info.rounds) || [];
  const recs = ivRecords(iv, "real");
  const used = new Set();
  const rows = rounds.map((r) => {
    const rec = ivRoundRecord(iv, r);
    if (rec) used.add(rec.id);
    const past = bookedPast(r);
    if (rec) return ivRecRow(rec, h("span", { class: "iv-rec-state done" }, t("Reviewed")));
    return h("button", { type: "button", class: "iv-rec" + (past ? "" : " ahead"), disabled: !past, "data-round": evTitle(r),
      onclick: (ev) => ivOpenRound(r, ev) },
    h("span", { class: "iv-rec-ic" }, icon("calendar")),
    h("span", { class: "iv-rec-main" }, h("span", { class: "iv-rec-t" }, evTitle(r)), h("span", { class: "iv-rec-d" }, ivWhen(r.at))),
    h("span", { class: "iv-rec-state" }, past ? t("Review it") : t("Not yet held")));
  });
  const others = recs.filter((x) => !used.has(x.id)).map((x) => ivRecRow(x));
  return h("div", { class: "iv-recs" },
    h("p", { class: "iv-ghint iv-rev-hint" }, t("After each round, note what was asked and how it went; the AI comments on every answer and adds the questions to the bank, marked as asked.")),
    rows.length || others.length ? h("div", { class: "iv-rec-list" }, rows, others)
      : h("p", { class: "muted iv-ghint" }, t("No round is booked for this application yet. Book the rounds in Applying, or record one here.")),
    h("button", { class: "btn sm iv-rev-other", onclick: (ev) => ivOpenRound(null, ev) }, icon("plus"), t("Record another round")));
}

// ---- the right column: a question of the bank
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
        display(e.title) || entryLabel(e), icon("external")),
      (q.asked || []).map((r) => h("span", { class: "iv-asked" }, t("Asked in {round}", { round: r })))),
    h("textarea", { class: "iv-qtext", spellcheck: "false", rows: 1, "aria-label": t("The question"), placeholder: t("What would they ask?"),
      oninput: (ev) => { ivType(src, path, "q", ev.target.value); ivDetailTools(); const row = $(`.iv-q[data-src='${CSS.escape(src)}'][data-path='${JSON.stringify(path)}'] .iv-qline`); if (row) { row.textContent = ev.target.value.trim() || t("(no question written)"); row.classList.toggle("ph", !ev.target.value.trim()); } } }, qtext),
    h("div", { class: "iv-state" }, h("span", { class: "iv-label" }, t("How ready you are")),
      uiSeg(["todo", "weak", "ready"].map((v) => ({ value: v, label: ivStatusName(v) })), st, (v) => ivSetStatus(src, path, v), { cls: "sm iv-status", label: t("How ready you are") })),
    h("div", { class: "iv-block" }, h("div", { class: "iv-label" }, t("Your answer")), answer, tools),
    ivPractice(src, path),
    ivBasis(e, cat),
    h("div", { class: "iv-block iv-fus" },
      h("div", { class: "iv-label row" }, h("span", null, t("Follow-ups")),
        h("button", { class: "btn icon sm ghost iv-fu-add", title: t("Add your own follow-up"), "aria-label": t("Add your own follow-up"), onclick: (ev) => ivAdd(src, { path }, ev) }, icon("plus"))),
      (q.follow_ups || []).length ? h("div", { class: "iv-fu-list" }, q.follow_ups.map((f, i) => ivFollow(src, [...path, i], f)))
        : h("p", { class: "muted iv-fu-none" }, t("What the interviewer asks after hearing your answer. Write the answer first, then let the AI follow up.")))));
}

// how this question went before: in mock interviews and in real rounds, newest first
function ivPractice(src, path) {
  const ref = ivRef(src, path);
  const iv = ivCur();
  const hits = [];
  for (const r of iv.sessions || []) (r.items || []).forEach((it) => { if (it.ref === ref) hits.push({ r, it }); });
  if (!hits.length) return null;
  hits.sort((a, b) => String(b.r.at).localeCompare(String(a.r.at)));
  return h("div", { class: "iv-block iv-practice" }, h("div", { class: "iv-label" }, t("How it went before")),
    hits.map(({ r, it }) => h("button", { type: "button", class: "iv-pr", onclick: () => { ivSetTab(r.kind === "mock" ? "mock" : "review"); IV.rec = r.id; paintInterview(); } },
      h("span", { class: "iv-pr-head" },
        h("span", { class: "iv-pr-t" }, r.kind === "mock" ? t("Mock interview, {when}", { when: ivWhen(r.at) }) : t("{round}, {when}", { round: r.round || t("A round"), when: ivWhen(r.at) })),
        it.score ? h("span", { class: "iv-pts" + (it.score >= 4 ? " hi" : it.score <= 2 ? " lo" : "") }, `${it.score}/5`)
          : it.went ? h("span", { class: "iv-went " + it.went }, ivWentName(it.went)) : null),
      it.feedback && h("span", { class: "iv-pr-fb" }, it.feedback))));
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
      h("button", { class: "btn icon sm ghost", title: t("Add your own follow-up"), "aria-label": t("Add your own follow-up"), onclick: (ev) => ivAdd(src, { path }, ev) }, icon("plus")),
      h("button", { class: "btn icon sm ghost danger", title: t("Delete this question"), "aria-label": t("Delete this question"), onclick: () => ivRemove(src, path) }, icon("trash"))),
    (f.follow_ups || []).map((x, i) => ivFollow(src, [...path, i], x)));
}

// ---- the right column: a record
function ivRecordPane() {
  const rec = IV.rec && ivRecord(IV.rec);
  if (!rec) {
    const mock = IV.tab === "mock";
    return h("div", { class: "iv-detail empty" }, h("div", { class: "iv-empty" },
      h("p", { class: "t" }, mock ? t("Pick a mock interview on the left to see how each answer was scored.") : t("Pick a round on the left to review it.")),
      h("p", null, mock ? t("Each answer is scored from 1 to 5 against your prepared answer and the facts in your resume, with what to say instead.")
        : t("Note the questions you were asked and how each went; the AI comments on every answer, writes what to prepare before the next round and adds the questions to the bank."))));
  }
  return rec.kind === "mock" ? ivMockRecord(rec) : ivRealRecord(rec);
}

function ivRecLink(it) {
  const at = it.ref && ivFromRef(it.ref);
  if (!at) return null;
  return h("button", { class: "btn sm ghost iv-rec-ref", onclick: () => { ivSetTab("bank"); IV.sel = at; IV.filter = "all"; paintInterview(); } },
    t("Open it in the question bank"), icon("chevRight"));
}

function ivMockRecord(rec) {
  return h("div", { class: "iv-detail" }, h("div", { class: "iv-paper" },
    h("div", { class: "iv-crumb" }, h("span", null, t("Mock interview")), h("span", null, ivWhen(rec.at)), h("span", { class: "spacer" }),
      h("button", { class: "btn icon sm ghost danger iv-rec-del", title: t("Delete this record"), "aria-label": t("Delete this record"), onclick: () => ivRecDelete(rec) }, icon("trash"))),
    h("div", { class: "iv-total" },
      h("span", { class: "iv-total-n" + ivScoreCls(rec.score) }, rec.score != null ? String(rec.score) : "–"), h("span", { class: "iv-total-of" }, t("out of 100"))),
    rec.summary && h("div", { class: "iv-block" }, h("div", { class: "iv-label" }, t("The interviewer's summary")), h("div", { class: "iv-sum", html: md(rec.summary) })),
    h("div", { class: "iv-block" }, h("div", { class: "iv-label" }, t("Each question")),
      (rec.items || []).map((it, i) => h("div", { class: "iv-item", "data-n": i },
        h("div", { class: "iv-item-head" }, h("span", { class: "iv-item-n" }, String(i + 1)), h("span", { class: "iv-item-q" }, it.q || t("(no question written)")),
          it.score ? h("span", { class: "iv-pts" + (it.score >= 4 ? " hi" : it.score <= 2 ? " lo" : "") }, `${it.score}/5`) : null),
        it.a && h("div", { class: "iv-item-a" }, h("span", { class: "iv-label" }, t("What you said")), h("p", null, it.a)),
        it.feedback && h("div", { class: "iv-item-fb" }, h("span", { class: "iv-label" }, t("Feedback")), h("div", { html: md(it.feedback) })),
        ivRecLink(it)))),
    h("div", { class: "iv-rec-foot" }, ui.chat.available && h("button", { class: "btn sm", onclick: () => { ivSetTab("mock"); IV.rec = null; paintInterview(); } }, icon("refresh"), t("Another mock interview")))));
}

function ivRealRecord(rec) {
  const field = (cls, value, placeholder, label, oninput, rows = 1) => h("textarea", { class: cls, rows, spellcheck: "false", placeholder, "aria-label": label, oninput }, value || "");
  const items = (rec.items || []).map((it, i) => h("div", { class: "iv-item edit", "data-n": i },
    h("div", { class: "iv-item-head" }, h("span", { class: "iv-item-n" }, String(i + 1)),
      field("iv-item-qin", it.q, t("What were you asked?"), t("The question"), (ev) => ivRecEdit(rec, (r) => { r.items[i].q = ev.target.value; })),
      h("button", { class: "btn icon sm ghost danger", title: t("Delete this question"), "aria-label": t("Delete this question"),
        onclick: () => ivItemRemove(rec, it) }, icon("trash"))),
    field("iv-item-ain", it.a, t("What you said, roughly"), t("What you said"), (ev) => ivRecEdit(rec, (r) => { r.items[i].a = ev.target.value; }), 2),
    h("div", { class: "iv-item-row" },
      uiSeg(["good", "ok", "poor"].map((v) => ({ value: v, label: ivWentName(v) })), it.went || null,
        (v) => ivRecEdit(rec, (r) => { r.items[i].went = v; }), { cls: "sm iv-went-seg", label: t("How it went") }),
      h("span", { class: "spacer" }),
      ivRecLink(it) || (it.q || "").trim() && h("button", { class: "btn sm ghost iv-to-bank", onclick: (ev) => openMenu(ev.currentTarget,
        ["tech", "behavior", "company", "intro", "reverse"].map((c) => ({ label: ivCatName(c), onClick: () => ivItemToBank(rec, i, c) })), { align: "end" }) },
      icon("plus"), t("Add to the question bank"))),
    it.feedback && h("div", { class: "iv-item-fb" }, h("span", { class: "iv-label" }, t("Feedback")), h("div", { html: md(it.feedback) }))));
  return h("div", { class: "iv-detail" }, h("div", { class: "iv-paper" },
    h("div", { class: "iv-crumb" }, h("span", null, t("Review")), h("span", null, ivWhen(rec.at)), h("span", { class: "spacer" }),
      h("button", { class: "btn icon sm ghost danger iv-rec-del", title: t("Delete this record"), "aria-label": t("Delete this record"), onclick: () => ivRecDelete(rec) }, icon("trash"))),
    h("input", { class: "iv-rec-round", value: rec.round || "", spellcheck: "false", placeholder: t("Which round, e.g. 1st interview"), "aria-label": t("Which round"),
      oninput: (ev) => ivRecEdit(rec, (r) => { r.round = ev.target.value; }) }),
    h("div", { class: "iv-block" },
      h("div", { class: "iv-label row" }, h("span", null, t("The questions you were asked")),
        h("button", { class: "btn icon sm ghost iv-item-add", title: t("Add a question"), "aria-label": t("Add a question"),
          onclick: () => { ivRecEdit(rec, (r) => { r.items.push({ q: "", a: "" }); }, { repaint: true }); setTimeout(() => { const xs = document.querySelectorAll(".iv-item-qin"); if (xs.length) xs[xs.length - 1].focus(); }, 0); } }, icon("plus"))),
      items.length ? items : h("p", { class: "muted iv-fu-none" }, t("Add each question you remember, or tell the AI about the round and let it note them."))),
    h("div", { class: "iv-block" }, h("div", { class: "iv-label" }, t("Your own notes")),
      field("iv-rec-notes", rec.notes, t("How it felt, what surprised you, what they seemed to care about…"), t("Your own notes"), (ev) => ivRecEdit(rec, (r) => { r.notes = ev.target.value; }), 3)),
    rec.summary && h("div", { class: "iv-block" }, h("div", { class: "iv-label" }, t("The AI's review")), h("div", { class: "iv-sum", html: md(rec.summary) })),
    h("div", { class: "iv-rec-foot" },
      h("button", { class: "btn primary iv-rev-ai", "data-ai": "ivrev:" + rec.id, disabled: !ui.chat.available, title: ui.chat.available ? null : missingAgentText(),
        onclick: () => ivReviewAsk(rec) }, icon("sparkle"), (rec.items || []).length ? t("Review it with the AI") : t("Tell the AI about this round")))));
}

// ---------------------------------------------------------------- the top bar
// one picker: the general preparation, then every application by how far it got (an interview is made the first time
// its application is picked), and interviews whose application is gone
function renderInterviewTools(el) {
  if (!IV.data) { el.replaceChildren(); return; }
  if (!H.data && !H.loading) loadHunt({ quiet: true }).then(() => { if (W.ws === "interview") renderWsTools(); });
  const apps = (H.data && H.data.applications) || [];
  const rank = (s) => { const i = IV_APP_ORDER.indexOf(s); return i < 0 ? IV_APP_ORDER.length : i; };
  const nextOf = (a) => nextSteps(a).find((e) => e.kind !== "apply") || null;
  const g = ivList().find((x) => ivIsGeneral(x));
  const opts = [{ value: g.id, label: t("General preparation"), desc: t("No particular application"), group: t("General"),
    hint: String(ivItems(g).length || ""), mark: () => icon("layers") }];
  const sorted = [...apps].sort((x, y) => rank(x.status) - rank(y.status)
    || String((nextOf(x) || {}).at || "9").localeCompare(String((nextOf(y) || {}).at || "9")) || String(y.updated || "").localeCompare(String(x.updated || "")));
  for (const a of sorted) {
    const iv = ivOfApp(a.id), nx = nextOf(a);
    const n = iv ? ivItems(iv).length : 0;
    opts.push({ value: iv ? iv.id : "app:" + a.id, label: `${(huntCompany(a.company) || {}).name || a.company} / ${a.role}`,
      desc: nx ? t("Next: {what}, {when}", { what: evTitle(nx), when: ivWhen(nx.at) }) : "", group: huntState(a.status),
      hint: n ? String(n) : "", mark: () => huntMark(a.status) });
  }
  for (const iv of ivList().filter((x) => !ivIsGeneral(x) && (x.info || {}).gone))
    opts.push({ value: iv.id, label: t("A deleted application"), desc: t("{n} question", { n: ivCount(iv.questions) }, "{n} questions"),
      group: t("Deleted applications"), mark: () => icon("archive") });
  const pick = uiSelect({ id: "iv-pick", label: t("Interview"), value: IV.cur, menuWidth: 380, search: true, marks: true, cls: "iv-pick",
    searchPlaceholder: t("Search a company or a role"), options: opts,
    onChange: async (v) => {
      await ivFlushAll();
      const id = String(v).startsWith("app:") ? await ivOpenApp(String(v).slice(4)) : v;
      if (!id) { renderWsTools(); return; }
      ivPick(id); paintInterview(); renderWsTools();
    } });
  const iv = ivCur();
  el.replaceChildren(pick.el,
    iv && !ivIsGeneral(iv) ? h("button", { class: "btn icon ghost", id: "iv-more", title: t("More"), "aria-label": t("More"), onclick: (e) => openMenu(e.currentTarget, [
      !(iv.info || {}).gone && { label: t("Open the application"), icon: "briefcase", onClick: () => { setWorkspace("fill"); openHunt("app", iv.app); } },
      { label: t("Delete this interview's preparation"), icon: "trash", danger: true, onClick: () => ivDelete(iv) }], { align: "end" }) }, icon("more")) : "",
    h("span", { class: "spacer" }));
}

async function ivDelete(iv) {
  const n = ivCount(iv.questions), k = (iv.sessions || []).length;
  const ok = await modal({ title: t("Delete the preparation for “{name}”?", { name: ivName(iv) }),
    message: t("Deleted with it: {questions}, {records}. The questions on your resume's entries are kept.",
      { questions: t("{n} question", { n }, "{n} questions"), records: t("{n} interview record", { n: k }, "{n} interview records") }), ok: t("Delete"), danger: true });
  if (!ok) return;
  try { IV.data = await api("DELETE", `/api/interviews/${encodeURIComponent(iv.id)}`); } catch (e) { toast(e.message); return; }
  ivPick(IV.data.general);
  paintInterview();
  renderWsTools();
}

// the chat's line about the screen: which interview, and which question or record is open
function interviewLine() {
  const iv = ivCur();
  if (!iv) return t("Interview preparation");
  const where = ivIsGeneral(iv) ? t("the general interview preparation") : t("the interview preparation for {job}", { job: ivName(iv) });
  if (IV.tab !== "bank") {
    const r = IV.rec && ivRecord(IV.rec);
    return r ? t("{where}, at the record of {when} ({what})", { where, when: ivWhen(r.at), what: r.kind === "mock" ? t("a mock interview") : r.round || t("a round") }) : where;
  }
  const q = IV.sel && ivAt(IV.sel.src, IV.sel.path);
  return q && (q.q || "").trim() ? t("{where}, at the question “{question}”", { where, question: q.q.trim().slice(0, 120) }) : where;
}

function interviewWelcome() {
  const iv = ivCur();
  const suggest = [
    iv && !ivIsGeneral(iv) ? t("What is this role most likely to test, and where am I weakest?") : t("Which of my experiences are interviewers most likely to drill into?"),
    t("Which of my prepared answers are weakest, and how should I improve them?"),
  ];
  return h("div", { class: "chat-welcome" },
    h("div", { class: "t" }, t("{agent}, as your interviewer", { agent: agentOf().short })),
    h("div", null, !ui.chat.available ? missingAgentText()
      : t("It predicts the questions with answers built from your resume, answers or follows up on any one, runs mock interviews with you here and reviews your real rounds.")),
    ui.chat.available && h("div", { class: "suggest" }, suggest.map((s) => h("button", { onclick: () => sendChat(s) }, s))));
}
