// Resume Studio UI kit: the controls the app uses instead of the platform's own.
// Native <select>, tooltips, colour picker and right-click menu look like Windows
// dialogs inside the page, so each one is rebuilt here on the app's tokens.
// Loaded before app.js; everything here is global on purpose (no build step).
"use strict";

const $ = (s, root = document) => root.querySelector(s);

// ================================================================ i18n
// window.I18N comes from /i18n.js (loaded first): {lang, dict, chosen, system, langs}.
// Keys are the English text; t("Saved"), t("{n} entry", {n}, "{n} entries") for counts.
const I18N = window.I18N || { lang: "en", dict: {}, langs: { en: "English" } };
// a count as the interface's language writes it: 21,726
const num = (n) => (Number.isInteger(n) && Math.abs(n) >= 1000 ? n.toLocaleString(I18N.lang) : String(n));
// names side by side: Chinese and Japanese set 、 between them, never a comma
const listOf = (xs) => xs.join(I18N.lang === "zh" || I18N.lang === "ja" ? "、" : ", ");
function t(key, vars = {}, other = null) {
  const n = vars.n;
  const hit = I18N.lang !== "en" ? I18N.dict[key] : undefined;
  let s;
  if (Array.isArray(hit)) s = hit[(n === 1 || (I18N.lang === "fr" && (n === 0 || n === 1)) || hit.length === 1) ? 0 : 1];
  else if (hit != null) s = hit;
  else s = other != null && n !== 1 ? other : key;
  return s.replace(/\{(\w+)\}/g, (m, k, at) => {
    if (!(k in vars)) return m;
    let v = typeof vars[k] === "number" ? num(vars[k]) : String(vars[k]);
    // Chinese sets a space between Han characters and a Latin word or number ("补齐 English 版")
    if (I18N.lang === "zh" && v) {
      if (HAN.test(s[at - 1] || "") && LATIN.test(v[0])) v = " " + v;
      if (HAN.test(s[at + m.length] || "") && LATIN.test(v[v.length - 1])) v += " ";
    }
    return v;
  });
}
const HAN = /[㐀-鿿豈-﫿]/, LATIN = /[A-Za-z0-9]/;
// the static page (index.html): the own text of elements marked data-t (child elements such as
// the chat tab's dot stay), and every title / placeholder / aria-label
function localizeStatic(root = document) {
  for (const el of root.querySelectorAll("[data-t]")) {
    const node = [...el.childNodes].find((n) => n.nodeType === Node.TEXT_NODE && n.textContent.trim());
    if (node) node.textContent = t(node.textContent.trim());
  }
  for (const attr of ["title", "placeholder", "aria-label"]) {
    for (const el of root.querySelectorAll(`[${attr}]`)) el.setAttribute(attr, t(el.getAttribute(attr)));
  }
  document.documentElement.lang = I18N.lang === "zh" ? "zh-CN" : I18N.lang;
}

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  let tip = null;
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "html") el.innerHTML = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (k === "checked") el.checked = v;
    else if (k === "title") tip = v;          // never a native tooltip: see setTip
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false || kid === true) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  if (tip) setTip(el, tip);
  if (el.classList.contains("field")) nameField(el);
  if (attrs && attrs["data-ai"] != null) markWorking(el);
  return el;
}

// a field's label is the name of the one control under it, also for a screen reader (its hint is not part of it)
function nameField(el) {
  const label = el.firstElementChild;
  if (!label || label.tagName !== "LABEL" || label.htmlFor) return;
  const bare = [...el.querySelectorAll("input, textarea")].filter((x) => !x.hasAttribute("aria-label") && !x.hasAttribute("aria-labelledby") && !x.closest("label"));
  const name = [...label.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data).join("").trim();
  if (bare.length === 1 && name) bare[0].setAttribute("aria-label", name);
}

// a button pressed twice does its work once: the second press while the first is out does nothing, nor does the
// second click of a double click (`ev`) once it is back
const ONCE = new Map();
function once(key, fn, ev = null) {
  if (ONCE.has(key)) return ONCE.get(key);
  if (ev && ev.detail > 1) return Promise.resolve();
  const p = Promise.resolve(fn()).finally(() => ONCE.delete(key));
  ONCE.set(key, p);
  return p;
}

// ---- buttons that start work running past the click (the AI, a scan) ----
// Like any app's loading button: from the click until the work ends the button spins in place of its icon and
// can't be pressed twice. `"data-ai": key` names the work (an entry, a company…), so the button keeps spinning
// through repaints, and the same work's other buttons spin with it. aiRun (chat.js) starts and ends the work.
const AI_WORK = new Map();   // key -> { chat }: chat is null while the request that starts it is out
function markWorking(el) {
  const on = AI_WORK.has(el.getAttribute("data-ai"));
  if (on) el.setAttribute("aria-busy", "true"); else el.removeAttribute("aria-busy");
  if (on && !el.disabled) { el.disabled = true; el.dataset.aiOff = "1"; }
  else if (!on && el.dataset.aiOff) { el.disabled = false; delete el.dataset.aiOff; }   // only what it disabled itself
}
function paintAiWorking() { for (const el of document.querySelectorAll("[data-ai]")) markWorking(el); }

// A change shows at once, also while the user types: the part of the page is rebuilt, and the field being
// typed in comes back with its text, caret and focus, so typing carries on as in any app. Only while an IME
// (pinyin, kana) is mid-word does the rebuild wait for the finished word, which a rebuild would break off.
let imeComposing = false, imeLater = null;
document.addEventListener("compositionstart", () => { imeComposing = true; }, true);
document.addEventListener("compositionend", () => {
  imeComposing = false;
  const later = imeLater; imeLater = null;
  if (later) setTimeout(later, 0);   // after the field's own input event
}, true);

function fieldKey(el, root) {
  const parts = [];
  for (let n = el; n && n !== root; n = n.parentElement) {
    parts.push([n.tagName, n.id, n.dataset.id, n.dataset.key, n.dataset.edit, n.dataset.page, n.getAttribute("name"),
      n.getAttribute("aria-label"), n.getAttribute("placeholder")].map((x) => x || "").join("|"));
    if (n.id) break;
  }
  return parts.join(">");
}

// a fold (<details data-fold="key">) the user opened stays open when its part of the page is drawn anew: take the
// keys before the redraw, open the same ones after (a refresh, a scan's news or an undo closed them, CI 2026-12-02)
const openFolds = (root) => new Set(root ? [...root.querySelectorAll("details[data-fold][open]")].map((d) => d.dataset.fold) : []);
function reopenFolds(root, keys) {
  if (!keys || !keys.size) return;
  for (const d of root.querySelectorAll("details[data-fold]")) if (keys.has(d.dataset.fold)) d.open = true;
}

// a box whose text is saved nowhere until it is added (data-draft="what for") keeps it through a repaint, also once
// the cursor is elsewhere: only the box being typed in came back, the others came back empty (2026-12-23)
function takeDrafts(root) {
  return [...root.querySelectorAll("[data-draft]")].filter((x) => x.value).map((x) => [x.dataset.draft, x.value]);
}
function putDrafts(root, drafts) {
  for (const [what, value] of drafts) {
    const box = [...root.querySelectorAll("[data-draft]")].find((x) => x.dataset.draft === what);
    if (box && !box.value) box.value = value;
  }
}
let repainting = false;   // the page is being drawn anew: a field taken off it was not left by the user
// The button in focus goes with the old page: its place in the new one takes the focus, so the keyboard goes on from
// there. Its spot is what names it and everything around it, compared from the inside out.
const spotPart = (n) => [n.tagName, n.id, ...Object.entries(n.dataset).filter(([k]) => !["tip", "tipLabel", "aiOff"].includes(k)).flat(),
  n.getAttribute("role"), n.getAttribute("name"), n.getAttribute("placeholder")].join("|");
function spotOf(el, root) {
  const parts = [];
  for (let n = el; n && n !== root; n = n.parentElement) { parts.push(spotPart(n)); if (n.id) break; }
  return parts;
}
function atSpot(el, root, parts) {
  let i = 0;
  for (let n = el; n && n !== root; n = n.parentElement) { if (spotPart(n) !== parts[i++]) return false; if (n.id) break; }
  return i === parts.length;
}
function keepFocus(root, draw) {
  const a = document.activeElement;
  if (!root || !a || a === root || !root.contains(a)) { draw(); return; }
  const parts = spotOf(a, root);
  const all = () => [...root.querySelectorAll(a.tagName)].filter((x) => atSpot(x, root, parts));
  const nth = Math.max(0, all().indexOf(a));
  draw();
  if (document.activeElement && document.activeElement !== document.body) return;
  const now = all(), spot = now[nth] || now[now.length - 1];
  if (spot) spot.focus({ preventScroll: true });
}
function repaintKeeping(root, draw) {
  const paint = () => {
    const drafts = root ? takeDrafts(root) : [], was = repainting;
    repainting = true;
    try { draw(); } finally { repainting = was; }
    if (drafts.length) putDrafts(root, drafts);
  };
  const a = document.activeElement;
  const typing = root && a && a !== root && root.contains(a) && a.matches("input, textarea, select") ? a : null;
  if (typing && imeComposing) { imeLater = () => repaintKeeping(root, draw); return; }
  if (!typing) { keepFocus(root, paint); return; }
  const key = fieldKey(typing, root);
  const same = (r) => [...r.querySelectorAll(typing.tagName)].filter((x) => fieldKey(x, root) === key);
  const nth = Math.max(0, same(root).indexOf(typing));
  const value = typing.value;
  let sel = null;
  try { sel = [typing.selectionStart, typing.selectionEnd, typing.selectionDirection]; } catch (e) { /* no caret */ }
  paint();
  if (document.activeElement && document.activeElement !== document.body && root.contains(document.activeElement)) return;   // a nested repaint did it
  const fresh = same(root);
  const spot = fresh[nth] || fresh[0];
  if (!spot) return;   // the field is gone from the new page
  // the new page's own field (its buttons read it), with what was typed in it
  const typed = spot.value !== value;
  if (typed) spot.value = value;
  if (spot.tagName === "TEXTAREA" && typeof autosizeFull === "function") autosizeFull(spot);
  spot.focus({ preventScroll: true });
  if (sel && sel[0] != null) try { spot.setSelectionRange(...sel); } catch (e) { /* no caret */ }
  if (typed) spot.dispatchEvent(new Event("retyped"));   // what hung on the typing (a list of suggestions) is worked out again
}

// Leaving a field by pressing a button: the page drawn anew between the press and its release would take the button
// away, and the press would do nothing. Such a redraw waits for the release (and the click that comes with it).
let pressing = false;
const afterPress = [];
const released = () => { pressing = false; setTimeout(() => { for (const fn of afterPress.splice(0)) fn(); }, 0); };
document.addEventListener("pointerdown", () => { pressing = true; }, true);
document.addEventListener("pointerup", released, true);
document.addEventListener("pointercancel", released, true);
window.addEventListener("blur", released);   // let go of outside the window
function whenReleased(fn) { if (pressing) afterPress.push(fn); else fn(); }

// a press beside a dialog closes it, except the second one of the double click that opened it
function besideDialog(close) {
  return (e) => { if (e.target === e.currentTarget && e.detail < 2) close(); };
}

// what a page shows when its data could not be loaded: why, and a way to try again (it said "Loading…" for good)
function loadFailed(why, again, what = t("This page could not be loaded")) {
  return h("div", { class: "dir-none load-failed", role: "alert" }, h("div", { class: "t" }, what),
    h("p", null, why), h("button", { class: "btn", onclick: (e) => { e.currentTarget.disabled = true; again(); } }, icon("refresh"), t("Try again")));
}

const ICONS = {
  palette: '<path d="M12 3a9 9 0 1 0 0 18c1.2 0 1.9-.9 1.9-1.9 0-1.3-1-1.6-1-2.7 0-.9.7-1.6 1.6-1.6H17a4 4 0 0 0 4-4C21 6.4 17 3 12 3z"/><path d="M7.6 11.5h.01M10 7.6h.01M14.6 7.6h.01" stroke-width="2.6"/>',
  monitor: '<rect x="3" y="4" width="18" height="12.5" rx="2"/><path d="M9 20.5h6M12 16.5v4"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
  moon: '<path d="M20 14.2A8.2 8.2 0 0 1 9.8 4a8.2 8.2 0 1 0 10.2 10.2z"/>',
  coffee: '<path d="M5 9h11v6a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4zM16 10.5h1.5a2.5 2.5 0 0 1 0 5H16M8.5 3v2.5M12.5 3v2.5"/>',
  leaf: '<path d="M5 19c0-9 5-14 15-14 0 10-5 14-11 14-2.2 0-4-1.3-4-4M5 21c.5-5 3.5-8.5 8-10"/>',
  database: '<ellipse cx="12" cy="5.5" rx="7.5" ry="2.8"/><path d="M4.500 5.500v13c0 1.500 3.400 2.800 7.500 2.800s7.500-1.300 7.500-2.800v-13M4.500 12c0 1.500 3.400 2.800 7.500 2.800s7.500-1.300 7.500-2.800"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  more: '<path d="M5 12h.01M12 12h.01M19 12h.01" stroke-width="3.2"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/>',
  archive: '<path d="M4 5h16v4H4zM5 9v10h14V9M9 13h6"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h8"/>',
  grip: '<path d="M9 6h.01M15 6h.01M9 12h.01M15 12h.01M9 18h.01M15 18h.01" stroke-width="3.2"/>',
  up: '<path d="m6 15 6-6 6 6"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  chev: '<path d="m7 10 5 5 5-5"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  quote: '<path d="M6 17c2-1 3-3 3-6V7H5v4h4M15 17c2-1 3-3 3-6V7h-4v4h4"/>',
  send: '<path d="M12 19V5M6 11l6-6 6 6"/>',
  toEnd: '<path d="M12 5v14M6 13l6 6 6-6"/>',
  slash: '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="m14.5 8.5-5 7"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor" stroke="none"/>',
  sparkle: '<path d="M12 3.5l1.9 5.1 5.1 1.9-5.1 1.9L12 17.5l-1.9-5.1L5 10.5l5.1-1.9z"/><path d="M19 16l.7 1.8 1.8.7-1.8.7L19 21l-.7-1.8-1.8-.7 1.8-.7z"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
  zoomIn: '<circle cx="11" cy="11" r="7"/><path d="M11 8v6M8 11h6M20 20l-4-4"/>',
  zoomOut: '<circle cx="11" cy="11" r="7"/><path d="M8 11h6M20 20l-4-4"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7.5V12l3 2"/>',
  alert: '<circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  folderOpen: '<path d="M3 8V6a1 1 0 0 1 1-1h5l2 2h8a1 1 0 0 1 1 1v2"/><path d="M3 8h17.5a1 1 0 0 1 1 1.2l-1.6 8A1 1 0 0 1 19 18H4.6a1 1 0 0 1-1-.8L2.1 9.2A1 1 0 0 1 3 8z"/>',
  git: '<circle cx="6" cy="6" r="2.2"/><circle cx="6" cy="18" r="2.2"/><circle cx="18" cy="9" r="2.2"/><path d="M6 8.2v7.6M18 11.2c0 3.5-4 3.3-10.4 5.5"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1.2l2-1.6-2-3.4-2.4 1a7 7 0 0 0-2-1.2L14 3h-4l-.5 2.6a7 7 0 0 0-2 1.2l-2.4-1-2 3.4 2 1.6A7 7 0 0 0 5 12c0 .4 0 .8.1 1.2l-2 1.6 2 3.4 2.4-1a7 7 0 0 0 2 1.2L10 21h4l.5-2.6a7 7 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6c.1-.4.1-.8.1-1.2z"/>',
  sliders: '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
  file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
  undo: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>',
  chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  agentClaude: '<path d="m4.7144 15.9555 4.7174-2.6471.079-.2307-.079-.1275h-.2307l-.7893-.0486-2.6956-.0729-2.3375-.0971-2.2646-.1214-.5707-.1215-.5343-.7042.0546-.3522.4797-.3218.686.0608 1.5179.1032 2.2767.1578 1.6514.0972 2.4468.255h.3886l.0546-.1579-.1336-.0971-.1032-.0972L6.973 9.8356l-2.55-1.6879-1.3356-.9714-.7225-.4918-.3643-.4614-.1578-1.0078.6557-.7225.8803.0607.2246.0607.8925.686 1.9064 1.4754 2.4893 1.8336.3643.3035.1457-.1032.0182-.0728-.164-.2733-1.3539-2.4467-1.445-2.4893-.6435-1.032-.17-.6194c-.0607-.255-.1032-.4674-.1032-.7285L6.287.1335 6.6997 0l.9957.1336.419.3642.6192 1.4147 1.0018 2.2282 1.5543 3.0296.4553.8985.2429.8318.091.255h.1579v-.1457l.1275-1.706.2368-2.0947.2307-2.6957.0789-.7589.3764-.9107.7468-.4918.5828.2793.4797.686-.0668.4433-.2853 1.8517-.5586 2.9021-.3643 1.9429h.2125l.2429-.2429.9835-1.3053 1.6514-2.0643.7286-.8196.85-.9046.5464-.4311h1.0321l.759 1.1293-.34 1.1657-1.0625 1.3478-.8804 1.1414-1.2628 1.7-.7893 1.36.0729.1093.1882-.0183 2.8535-.607 1.5421-.2794 1.8396-.3157.8318.3886.091.3946-.3278.8075-1.967.4857-2.3072.4614-3.4364.8136-.0425.0304.0486.0607 1.5482.1457.6618.0364h1.621l3.0175.2247.7892.522.4736.6376-.079.4857-1.2142.6193-1.6393-.3886-3.825-.9107-1.3113-.3279h-.1822v.1093l1.0929 1.0686 2.0035 1.8092 2.5075 2.3314.1275.5768-.3218.4554-.34-.0486-2.2039-1.6575-.85-.7468-1.9246-1.621h-.1275v.17l.4432.6496 2.3436 3.5214.1214 1.0807-.17.3521-.6071.2125-.6679-.1214-1.3721-1.9246L14.38 17.959l-1.1414-1.9428-.1397.079-.674 7.2552-.3156.3703-.7286.2793-.6071-.4614-.3218-.7468.3218-1.4753.3886-1.9246.3157-1.53.2853-1.9004.17-.6314-.0121-.0425-.1397.0182-1.4328 1.9672-2.1796 2.9446-1.7243 1.8456-.4128.164-.7164-.3704.0667-.6618.4008-.5889 2.386-3.0357 1.4389-1.882.929-1.0868-.0062-.1579h-.0546l-6.3385 4.1164-1.1293.1457-.4857-.4554.0608-.7467.2307-.2429 1.9064-1.3114Z" fill="#D97757" stroke="none"/>',
  agentCodex: '<g transform="translate(-1.333 -1.333) scale(1.333)"><path fill-rule="evenodd" d="M9.002 1.75c1.114 0 2.134.405 2.922 1.072q.392-.072.806-.073a4.523 4.523 0 0 1 4.447 5.326 4.524 4.524 0 0 1-1.922 7.18 4.52 4.52 0 0 1-4.256 2.995 4.5 4.5 0 0 1-2.923-1.073q-.391.072-.805.074a4.523 4.523 0 0 1-4.448-5.327 4.5 4.5 0 0 1-1.066-2.69l-.007-.233a4.53 4.53 0 0 1 2.994-4.258A4.525 4.525 0 0 1 9.002 1.75m0 1.328a3.2 3.2 0 0 0-3.087 2.367.67.67 0 0 1-.47.47 3.197 3.197 0 0 0-1.43 5.346.67.67 0 0 1 .17.64q-.106.398-.108.828A3.195 3.195 0 0 0 8.1 15.815l.087-.017a.66.66 0 0 1 .552.188 3.197 3.197 0 0 0 5.346-1.432l.028-.083a.66.66 0 0 1 .442-.386 3.2 3.2 0 0 0 2.368-3.086c0-.882-.358-1.681-.937-2.26a.66.66 0 0 1-.17-.64q.107-.397.108-.828A3.196 3.196 0 0 0 11.9 4.185a.66.66 0 0 1-.64-.171 3.19 3.19 0 0 0-2.093-.933z" clip-rule="evenodd"/><path d="M13.333 11.418a.665.665 0 0 1 0 1.33h-2.5a.665.665 0 1 1 0-1.33zM6.741 7.347a.665.665 0 0 1 .912.228l1.25 2.083a.67.67 0 0 1 0 .685l-1.25 2.083a.666.666 0 0 1-1.14-.685L7.557 10 6.513 8.259a.665.665 0 0 1 .228-.912"/></g>',
  agentQwen: '<path fill-rule="evenodd" d="M12.604 1.34q.59 1.035 1.174 2.075a.18.18 0 0 0 .157.091h5.552q.26 0 .446.327l1.454 2.57c.19.337.24.478.024.837q-.39.646-.76 1.3l-.367.658c-.106.196-.223.28-.04.512l2.652 4.637c.172.301.111.494-.043.77q-.656 1.177-1.335 2.34c-.159.272-.352.375-.68.37a43 43 0 0 0-2.327.016.1.1 0 0 0-.081.05 575 575 0 0 1-2.705 4.74c-.169.293-.38.363-.725.364q-1.495.005-3.017.002a.54.54 0 0 1-.465-.271l-1.335-2.323a.09.09 0 0 0-.083-.049H4.982a1.8 1.8 0 0 1-.805-.092l-1.603-2.77a.54.54 0 0 1-.002-.54l1.207-2.12a.2.2 0 0 0 0-.197 551 551 0 0 1-1.875-3.272l-.79-1.395c-.16-.31-.173-.496.095-.965q.697-1.22 1.387-2.436c.132-.234.304-.334.584-.335a338 338 0 0 1 2.589-.001.12.12 0 0 0 .107-.063l2.806-4.895a.49.49 0 0 1 .422-.246c.524-.001 1.053 0 1.583-.006L11.704 1c.341-.003.724.032.9.34m-3.432.403a.06.06 0 0 0-.052.03L6.254 6.788a.16.16 0 0 1-.135.078H3.253q-.084 0-.041.074l5.81 10.156q.037.062-.034.063l-2.795.015a.22.22 0 0 0-.2.116l-1.32 2.31q-.066.117.068.118l5.716.008q.068 0 .104.061l1.403 2.454q.069.122.139 0l5.006-8.76.783-1.382a.055.055 0 0 1 .096 0l1.424 2.53a.12.12 0 0 0 .107.062l2.763-.02a.04.04 0 0 0 .035-.02.04.04 0 0 0 0-.04l-2.9-5.086a.11.11 0 0 1 0-.113l.293-.507 1.12-1.977q.036-.062-.035-.062H9.2q-.088 0-.043-.077l1.434-2.505a.11.11 0 0 0 0-.114L9.225 1.774a.06.06 0 0 0-.053-.031m6.29 8.02q.07 0 .034.06l-.832 1.465-2.613 4.585a.06.06 0 0 1-.05.029.06.06 0 0 1-.05-.029L8.498 9.841q-.03-.051.028-.054l.216-.012 6.722-.012z" clip-rule="evenodd"/>',
  agentPi: '<path fill-rule="evenodd" d="M5 5h10.52v7H12v3.52H8.48V19H5zm3.48 3.48V12H12V8.48zM15.52 12H19v7h-3.48z"/>',
  agentDeepSeek: '<path d="M23.748 4.651c-.254-.124-.364.113-.512.233-.051.04-.094.09-.137.137-.372.397-.806.657-1.373.626-.829-.046-1.537.214-2.163.848-.133-.782-.575-1.248-1.247-1.548-.352-.155-.708-.311-.955-.65-.172-.24-.219-.509-.305-.774-.055-.16-.11-.323-.293-.35-.2-.031-.278.136-.356.276-.313.572-.434 1.202-.422 1.84.027 1.436.633 2.58 1.838 3.393.137.094.172.187.129.323-.082.28-.18.553-.266.833-.055.179-.137.218-.328.14a5.5 5.5 0 0 1-1.737-1.179c-.857-.828-1.631-1.743-2.597-2.46a12 12 0 0 0-.689-.47c-.985-.957.13-1.743.387-1.836.27-.098.094-.433-.778-.428-.872.003-1.67.295-2.687.685a3 3 0 0 1-.465.136 9.6 9.6 0 0 0-2.883-.101c-1.885.21-3.39 1.1-4.497 2.622C.082 8.776-.231 10.854.152 13.02c.403 2.284 1.568 4.175 3.36 5.653 1.857 1.533 3.997 2.284 6.438 2.14 1.482-.085 3.132-.284 4.994-1.86.47.234.962.328 1.78.398.629.058 1.235-.031 1.705-.129.735-.155.684-.836.418-.961-2.155-1.004-1.682-.595-2.112-.926 1.095-1.295 2.768-3.598 3.284-6.733.05-.346.115-.834.108-1.114-.004-.171.035-.238.23-.257a4.2 4.2 0 0 0 1.545-.475c1.397-.763 1.96-2.016 2.093-3.517.02-.23-.004-.467-.247-.588M11.58 18.168c-2.088-1.642-3.101-2.183-3.52-2.16-.39.024-.32.472-.234.763.09.288.207.487.371.74.114.167.192.416-.113.603-.673.416-1.842-.14-1.897-.168-1.361-.801-2.5-1.86-3.301-3.306-.775-1.393-1.225-2.888-1.299-4.482-.02-.385.094-.522.477-.592a4.7 4.7 0 0 1 1.53-.038c2.131.311 3.946 1.264 5.467 2.774.868.86 1.525 1.887 2.202 2.89.72 1.066 1.494 2.082 2.48 2.915.348.291.626.513.892.677-.802.09-2.14.109-3.055-.615zm1.001-6.44a.306.306 0 0 1 .415-.287.3.3 0 0 1 .113.074.3.3 0 0 1 .086.214c0 .17-.136.307-.308.307a.303.303 0 0 1-.306-.307m3.11 1.596c-.2.081-.4.151-.591.16a1.25 1.25 0 0 1-.798-.254c-.274-.23-.47-.358-.551-.758a1.7 1.7 0 0 1 .015-.588c.07-.327-.007-.537-.238-.727-.188-.156-.426-.199-.689-.199a.6.6 0 0 1-.254-.078.253.253 0 0 1-.114-.358 1 1 0 0 1 .192-.21c.356-.202.767-.136 1.146.016.352.144.618.408 1.001.782.392.451.462.576.685.915.176.264.336.536.446.848.066.194-.02.353-.25.45"/>',
  refresh: '<path d="M20 11a8 8 0 0 0-14.6-4.5M4 4v3h3"/><path d="M4 13a8 8 0 0 0 14.6 4.5M20 20v-3h-3"/>',
  external: '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  translate: '<path d="M4 5h8M8 3v2M5.5 5c.8 3 3 5.5 6 7M10.5 5c-.8 3-3 5.5-6 7"/><path d="m13 21 4-9 4 9M14.4 18h5.2"/>',
  compress: '<path d="M4 12h16"/><path d="M12 2.5V9M9 6l3 3 3-3"/><path d="M12 21.5V15M9 18l3-3 3 3"/>',
  scissors: '<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><path d="M8 7.5 20 17M8 16.5 20 7"/>',
  clipboard: '<rect x="6" y="4" width="12" height="17" rx="2"/><path d="M9 4.5V3h6v1.5"/>',
  selectAll: '<rect x="4" y="4" width="16" height="16" rx="2" stroke-dasharray="3 2.4"/><path d="M8 12h8"/>',
  pen: '<path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17v3z"/>',
  chevRight: '<path d="m10 7 5 5-5 5"/>',
  chevLeft: '<path d="m14 7-5 5 5 5"/>',
  rewind: '<path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3L4.5 8.9"/><path d="M4.5 4.5v4.4h4.4"/>',
  history: '<path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3L4.5 8.9"/><path d="M4.5 4.5v4.4h4.4"/><path d="M12 8v4.2l2.8 1.8"/>',
  commit: '<circle cx="12" cy="12" r="3.2"/><path d="M3 12h5.8M15.2 12H21"/>',
  clip: '<path d="m20 11.5-8.2 8.2a5 5 0 0 1-7.1-7.1l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7l-8.4 8.4a1.7 1.7 0 0 1-2.4-2.4l7.8-7.8"/>',
  fork: '<circle cx="6" cy="5" r="2"/><circle cx="18" cy="5" r="2"/><circle cx="12" cy="19" r="2"/><path d="M6 7v2a3 3 0 0 0 3 3h6a3 3 0 0 0 3-3V7M12 12v5"/>',
  shield: '<path d="M12 3 5 6v5c0 4.4 3 8.3 7 9.5 4-1.2 7-5.1 7-9.5V6z"/><path d="m9 12 2 2 4-4"/>',
  hand: '<path d="M8 13V6a1.5 1.5 0 0 1 3 0v6M11 11V4.5a1.5 1.5 0 0 1 3 0V11M14 11V6a1.5 1.5 0 0 1 3 0v8a6 6 0 0 1-6 6h-.6a6 6 0 0 1-4.6-2.2L3.5 15a1.6 1.6 0 0 1 2.4-2.1L8 15"/>',
  plan: '<path d="M9 6h11M9 12h11M9 18h11"/><path d="m3.5 6 1 1 2-2M3.5 12l1 1 2-2"/><circle cx="5" cy="18" r="1.2"/>',
  bolt: '<path d="M13 3 5 13.5h6L10 21l8-10.5h-6z"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z"/>',
  pin: '<path d="M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.3"/>',
  home: '<path d="M4 11 12 4l8 7M6 9.5V20h12V9.5"/><path d="M10 20v-5h4v5"/>',
  briefcase: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V7M3 13h18"/>',
  outline: '<path d="M9 6h11M12 12h8M12 18h8"/><path d="M4.5 6h.01M7.5 12h.01M7.5 18h.01" stroke-width="3"/>',
  panelRight: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M14.5 4v16"/>',
  // the database views' own (web/dbview.js)
  text: '<path d="M5 7h14M5 12h14M5 17h9"/>',
  option: '<circle cx="12" cy="12" r="8.5"/><path d="m8.5 10.8 3.5 3.5 3.5-3.5"/>',
  calendar: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/>',
  list: '<path d="M9 7h11M9 12h11M9 17h11M4.5 7h.01M4.5 12h.01M4.5 17h.01" stroke-width="2.2"/>',
  table: '<rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M3.5 10h17M9.5 10v9"/>',
  columns: '<rect x="3.5" y="5" width="4.5" height="14" rx="1.2"/><rect x="9.75" y="5" width="4.5" height="10" rx="1.2"/><rect x="16" y="5" width="4.5" height="7" rx="1.2"/>',
  minus: '<path d="M5 12h14"/>',
  map: '<path d="M9 4 3.5 6v14L9 18l6 2 5.5-2V4L15 6z"/><path d="M9 4v14M15 6v14"/>',
  gantt: '<path d="M4 6h9M7 12h10M10 18h10" stroke-width="3" stroke-linecap="round"/>',
  download: '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>',
  filter: '<path d="M4 6h16M7 12h10M10 18h4"/>',
  sort: '<path d="M7 4v16M4 7l3-3 3 3M17 20V4M14 17l3 3 3-3"/>',
  sortUp: '<path d="M12 19V5M6 11l6-6 6 6"/>',
  sortDown: '<path d="M12 5v14M6 13l6 6 6-6"/>',
  layers: '<path d="m12 4 8.5 4.5L12 13 3.5 8.5z"/><path d="m3.5 12.5 8.5 4.5 8.5-4.5M3.5 16.5 12 21l8.5-4.5"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
  eyeOff: '<path d="M10.6 6.6A9 9 0 0 1 12 6.5c6 0 9.5 5.5 9.5 5.5a15 15 0 0 1-2.6 3.1M6.4 7.7A15 15 0 0 0 2.5 12S6 18.5 12 18.5a9 9 0 0 0 4.1-1M4 4l16 16"/>',
  wrap: '<path d="M4 6h16M4 12h13a3 3 0 0 1 0 6h-4M4 18h5"/><path d="m15 16-2 2 2 2"/>',
  compass: '<circle cx="12" cy="12" r="9"/><path d="m15.8 8.2-2.4 5.2-5.2 2.4 2.4-5.2z"/>',
  apps: '<circle cx="6" cy="6" r="1.6"/><circle cx="12" cy="6" r="1.6"/><circle cx="18" cy="6" r="1.6"/><circle cx="6" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="18" cy="12" r="1.6"/><circle cx="6" cy="18" r="1.6"/><circle cx="12" cy="18" r="1.6"/><circle cx="18" cy="18" r="1.6"/>',
};
// a field holding a web address: an open button at its end, there whenever the text is an http(s) address,
// so a link is one click away wherever it is typed (it opens in the everyday browser)
const isWebUrl = (v) => /^https?:\/\/\S+$/i.test(String(v || "").trim());
function linkOpen(input) {
  const btn = h("button", { type: "button", class: "btn icon sm ghost link-open", title: t("Open it in your everyday browser"), "aria-label": t("Open it in your everyday browser"),
    onclick: () => openInBrowser(input.value.trim()) }, icon("external"));
  const wrap = h("span", { class: "link-in" }, input, btn);
  const sync = () => wrap.classList.toggle("has-url", isWebUrl(input.value));
  input.addEventListener("input", sync);
  sync();
  return wrap;
}

// a search box with the app's own way to empty it (the browser's own cross is hidden, style.css)
function clearable(input) {
  const x = h("button", { type: "button", class: "search-x", title: t("Clear"), "aria-label": t("Clear"), onmousedown: (e) => e.preventDefault(),
    onclick: () => {
      input.value = "";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      const now = input.isConnected ? input : input.id && document.getElementById(input.id);   // drawn anew by its own search
      if (now) now.focus();
    } }, icon("x"));
  return h("span", { class: "search-wrap" }, input, x);
}

function icon(name) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("class", "i");
  s.setAttribute("aria-hidden", "true");
  s.innerHTML = ICONS[name] || "";
  return s;
}

// ================================================================ drag to reorder
// A Notion-style six-dot handle. Rows are the `.sort-row` children of one parent; while
// dragging, the row moves through the list live, and onMove(from, to) runs on drop.
// The arrow keys move a focused handle one step.
function dragHandle(onMove, label = t("Drag to reorder")) {
  const btn = h("button", { type: "button", class: "btn icon sm ghost drag-handle", title: label, "aria-label": label }, icon("grip"));
  const rowsOf = (row) => [...row.parentElement.children].filter((x) => x.classList.contains("sort-row"));
  btn.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const row = btn.closest(".sort-row");
    const list = row.parentElement, home = row.nextSibling, from = rowsOf(row).indexOf(row);
    // listen on window, not pointer capture: moving the row in the DOM would drop the capture
    row.classList.add("lifted");
    document.body.classList.add("sorting");
    const move = (ev) => {
      const others = rowsOf(row).filter((x) => x !== row);
      const before = others.find((x) => { const r = x.getBoundingClientRect(); return ev.clientY < r.top + r.height / 2; });
      const at = before || (others.length ? others[others.length - 1].nextSibling : null);
      if (at !== row && at !== row.nextSibling) list.insertBefore(row, at);
    };
    const end = (ev) => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
      row.classList.remove("lifted");
      document.body.classList.remove("sorting");
      const to = rowsOf(row).indexOf(row);
      if (ev.type === "pointercancel") { list.insertBefore(row, home); return; }
      if (to !== from) onMove(from, to);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  });
  btn.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
    e.preventDefault();
    const row = btn.closest(".sort-row"), rows = rowsOf(row), from = rows.indexOf(row);
    const to = from + (e.key === "ArrowUp" ? -1 : 1);
    if (to >= 0 && to < rows.length) onMove(from, to);
  });
  return btn;
}

// ================================================================ tooltips
// No element keeps a native `title`: it becomes data-tip (and the accessible name of
// icon-only buttons), and one styled tooltip follows the pointer's target.
function setTip(el, text) {
  if (text) el.setAttribute("data-tip", text); else el.removeAttribute("data-tip");
  // icon-only buttons are named by their tooltip, unless they already carry their own name
  const iconOnly = !el.textContent.trim() && /^(BUTTON|A)$/.test(el.tagName) && !el.hasAttribute("aria-label");
  if (iconOnly || el.hasAttribute("data-tip-label")) {
    if (text) { el.setAttribute("aria-label", text); el.setAttribute("data-tip-label", ""); }
  }
  if (Tip.target === el) { if (text) Tip.el.textContent = text; else hideTip(); }
}
function adoptTitles(root) {
  if (root.nodeType !== 1) return;
  if (root.hasAttribute("title")) { const t = root.getAttribute("title"); root.removeAttribute("title"); setTip(root, t); }
  for (const el of root.querySelectorAll("[title]")) { const t = el.getAttribute("title"); el.removeAttribute("title"); setTip(el, t); }
}
const Tip = { el: null, target: null, timer: 0 };
function hideTip() {
  clearTimeout(Tip.timer);
  Tip.target = null;
  if (Tip.el) Tip.el.classList.remove("show");
}
// text cut to an ellipsis shows in full on hover, like a tip: the nearest such box under the pointer,
// unless a tip of its own (data-tip) is closer
function cutBox(el) {
  for (let n = el, i = 0; n && n !== document.body && i < 4; n = n.parentElement, i++) {
    if (n.hasAttribute("data-tip")) return null;
    if (n.scrollWidth > n.clientWidth + 1 && getComputedStyle(n).textOverflow === "ellipsis" && n.innerText.trim()) return n;
  }
  return null;
}
function showTip(t) {
  const text = t.getAttribute("data-tip") || (t.hasAttribute("data-tip") ? "" : t.innerText.trim());
  if (!text || !t.isConnected || Float.cur && Float.cur.anchor === t) return;
  if (!Tip.el) { Tip.el = h("div", { class: "tip", role: "tooltip" }); document.body.append(Tip.el); }
  const el = Tip.el;
  el.textContent = text;
  el.classList.toggle("from-chat", !!t.closest(".pane.left"));
  el.style.left = "0px"; el.style.top = "0px";
  el.classList.add("show");
  const r = t.getBoundingClientRect(), w = el.offsetWidth, ht = el.offsetHeight;
  let top = r.bottom + 7, side = "bottom";
  if (top + ht > innerHeight - 6) { top = r.top - ht - 7; side = "top"; }
  const left = Math.max(6, Math.min(r.left + r.width / 2 - w / 2, innerWidth - w - 6));
  el.style.left = left + "px"; el.style.top = top + "px"; el.dataset.side = side;
}
function initTips() {
  adoptTitles(document.body);
  new MutationObserver((muts) => {
    for (const m of muts) {
      if (m.type === "attributes") { if (m.target.hasAttribute("title")) adoptTitles(m.target); }
      else for (const n of m.addedNodes) adoptTitles(n);
    }
  }).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["title"] });
  // disabled buttons get no pointer events in Chromium, so track the pointer position instead
  document.addEventListener("pointermove", (e) => {
    const under = document.elementFromPoint(e.clientX, e.clientY);
    const t = under && (cutBox(under) || under.closest("[data-tip]"));
    if (t === Tip.target) return;
    hideTip();
    if (!t) return;
    Tip.target = t;
    Tip.timer = setTimeout(() => showTip(t), 420);
  }, { passive: true });
  for (const ev of ["pointerdown", "keydown", "wheel"]) document.addEventListener(ev, hideTip, true);
  document.addEventListener("scroll", hideTip, true);
  document.documentElement.addEventListener("pointerleave", hideTip);
}

// ================================================================ floating panels
// One floating panel at a time (menus, listboxes, pickers). It sits on the body,
// flips above its anchor when there is no room below and closes on outside click,
// Escape, scrolling elsewhere or resize.
const Float = { cur: null };
function openFloat(anchor, panel, { place = "bottom", align = "start", minWidth = 0, within = null, hold = false, onClose = null, focus = null } = {}) {
  closeFloat();
  panel.classList.add("float");
  panel.classList.toggle("from-chat", !!(anchor.closest && anchor.closest(".pane.left")));   // the chat's type sizes (style.css)
  document.body.append(panel);
  const f = { anchor, panel, place, align, minWidth, within, onClose };
  Float.cur = f;
  if (anchor.setAttribute) anchor.setAttribute("aria-expanded", "true");
  hideTip();
  placeFloat(f);
  // a list that is searched keeps the width it opened with: it does not shrink and grow with every letter typed
  if (hold) { panel.style.width = Math.ceil(panel.getBoundingClientRect().width) + "px"; placeFloat(f); }
  requestAnimationFrame(() => panel.classList.add("in"));
  if (focus) focus.focus({ preventScroll: true });   // at once: the next key press must land in the panel
  return f;
}
// The header's empty spots move the window (style.css .topbar): the part of it a panel lies over must not, so one
// empty box covers that part. The panel itself can't say so: see .bar-shield in style.css.
function shieldBar(p) {
  const bar = document.querySelector(".own-titlebar .topbar");
  const old = document.querySelector(".bar-shield");
  // the panel's own place, not where its opening movement has it just now
  const b = bar && p && p.isConnected ? bar.getBoundingClientRect() : null;
  const r = b && { left: parseFloat(p.style.left), top: parseFloat(p.style.top), width: p.offsetWidth, bottom: parseFloat(p.style.top) + p.offsetHeight };
  if (!b || r.top >= b.bottom || r.bottom <= b.top) { if (old) old.remove(); return; }
  const box = old || document.body.appendChild(h("div", { class: "bar-shield", "aria-hidden": "true" }));
  Object.assign(box.style, { left: r.left + "px", top: Math.max(0, r.top) + "px", width: r.width + "px", height: b.bottom - Math.max(0, r.top) + "px" });
}
function placeFloat(f) { fitFloat(f); shieldBar(f.panel); }
function fitFloat(f) {
  const p = f.panel, r = f.anchor.getBoundingClientRect();
  const W = innerWidth, H = innerHeight, gap = 5, pad = 8;
  // As wide as what it holds, never narrower than what opened it, never a width guessed for one text size and one
  // language (docs/SETTINGS.md, Lists and menus). `within`: from the anchor to the right edge of the pane it is in.
  const pane = f.within && f.anchor.closest && f.anchor.closest(f.within);
  if (pane) p.style.width = p.style.maxWidth = Math.max(r.width, pane.getBoundingClientRect().right - r.left - 10) + "px";
  const least = f.minWidth === "anchor" ? r.width : f.minWidth;
  p.style.minWidth = least ? `max(${least}px, var(--least, 0px))` : "";   // a list's own least width (--least) counts too
  p.style.maxHeight = "";
  // never over the window's title bar (the top bar, where the minimise / maximise / close buttons sit) unless the
  // anchor is in it: a list that grew upward covered those buttons (2026-11-14)
  const bar = document.querySelector(".topbar");
  const barBottom = bar ? bar.getBoundingClientRect().bottom : 0;
  const ceil = r.top >= barBottom ? Math.max(pad, barBottom + 4) : pad;
  const roomBelow = H - r.bottom - gap - pad, roomAbove = r.top - gap - ceil;
  const natural = p.scrollHeight;
  // like the platform's own lists: open on the side asked for while it has room for a usable list (it scrolls
  // inside); flip only when that side can't hold one and the other side has more room
  const usable = Math.min(natural, 240);
  let below = f.place !== "top";
  if (below && roomBelow < usable && roomAbove > roomBelow) below = false;
  else if (!below && roomAbove < usable && roomBelow > roomAbove) below = true;
  p.style.maxHeight = Math.max(120, below ? roomBelow : roomAbove) + "px";
  const ph = p.offsetHeight, pw = p.offsetWidth;
  if (f.place === "over") {   // over the anchor itself (a table cell edited in place)
    p.style.maxHeight = H - ceil - pad + "px";   // a text longer than the window scrolls in its box
    p.style.top = Math.max(ceil, Math.min(r.top, H - p.offsetHeight - pad)) + "px";
    p.style.left = Math.max(pad, Math.min(r.left, W - p.offsetWidth - pad)) + "px";
    p.dataset.side = "over";
    return;
  }
  const top = below ? r.bottom + gap : r.top - gap - ph;
  let left = f.align === "end" ? r.right - pw : f.align === "center" ? r.left + r.width / 2 - pw / 2 : r.left;
  left = Math.max(pad, Math.min(left, W - pw - pad));
  p.style.top = Math.max(below ? pad : ceil, top) + "px";
  p.style.left = left + "px";
  p.dataset.side = below ? "bottom" : "top";
}
function closeFloat() {
  const f = Float.cur;
  if (!f) return;
  Float.cur = null;
  if (f.anchor.setAttribute) f.anchor.setAttribute("aria-expanded", "false");
  f.panel.remove();
  shieldBar(null);
  if (f.onClose) f.onClose();
}
function pointAnchor(x, y) {
  return { getBoundingClientRect: () => new DOMRect(x, y, 0, 0), contains: () => false };
}
// A press outside closes the panel. A press on what opened it closes it too (a dropdown, a cell, a menu button:
// pressed again, it shuts, as in every app), and the click that follows is swallowed so it doesn't open it again.
// Typing places (a combobox's input) keep it open: a press there moves the caret.
const typingPlace = (el) => el.closest && el.closest("input, textarea, [contenteditable=''], [contenteditable=true]");
document.addEventListener("pointerdown", (e) => {
  Float.swallow = null;
  const f = Float.cur;
  if (!f || f.panel.contains(e.target)) return;
  // what opened it may have been drawn anew meanwhile (a table cell when the table refreshed): an element with the
  // same data-float-key stands for it, so the press still closes rather than closing and opening again
  const key = f.anchor.isConnected === false && f.anchor.dataset && f.anchor.dataset.floatKey;
  const same = key ? e.target.closest && e.target.closest(`[data-float-key="${CSS.escape(key)}"]`) : null;
  const anchor = f.anchor.contains(e.target) ? f.anchor : same;
  if (anchor) {
    if (e.button !== 0 || typingPlace(e.target)) return;
    Float.swallow = anchor;
  }
  closeFloat();
}, true);
document.addEventListener("click", (e) => {
  const a = Float.swallow;
  Float.swallow = null;
  if (a && a.contains(e.target)) { e.stopPropagation(); e.preventDefault(); }
}, true);
// something scrolled (the chat streaming, the form): follow the anchor; close only once it is off screen
document.addEventListener("scroll", (e) => {
  const f = Float.cur;
  if (!f || f.panel.contains(e.target)) return;
  const r = f.anchor.getBoundingClientRect();
  if (r.bottom < 0 || r.top > innerHeight) closeFloat(); else placeFloat(f);
}, true);

// ---- how smoothly things scroll under the user's own wheel or touchpad -------------------------
// 2026-11-15: the outline's panel felt half a beat late under a touchpad's two-finger scroll, which no headless
// browser reproduces. Each gesture is measured here (timings only: no text of the page) and kept in
// resume-studio-data/diag/scroll.jsonl, so it is judged from numbers of the real window.
const ScrollProbe = { on: null, renders: 0 };
function probeQuantiles(xs) {
  const s = [...xs].sort((a, b) => a - b);
  const q = (p) => (s.length ? Math.round(s[Math.min(s.length - 1, Math.floor(p * s.length))] * 10) / 10 : null);
  return { n: s.length, p50: q(0.5), p95: q(0.95), max: s.length ? Math.round(s[s.length - 1] * 10) / 10 : null };
}
function finishProbe(g) {
  if (ScrollProbe.on === g) ScrollProbe.on = null;
  cancelAnimationFrame(g.raf);
  if (g.obs) g.obs.disconnect();
  if (g.mo) g.mo.disconnect();
  if (g.wheels.length < 6) return;
  const gaps = g.frames.slice(1).map((x, i) => x - g.frames[i]);
  const dts = g.wheels.slice(1).map((w, i) => w[0] - g.wheels[i][0]);
  const summary = { at: new Date().toISOString(), panel: g.kind, dpr: devicePixelRatio, size: [innerWidth, innerHeight],
    wheels: g.wheels.length, wheel_dt: probeQuantiles(dts), delta: probeQuantiles(g.wheels.map((w) => Math.abs(w[1]))),
    delta_modes: [...new Set(g.wheels.map((w) => w[2]))], first: g.wheels.slice(0, 12),
    frames: probeQuantiles(gaps), slow_frames: gaps.filter((x) => x > 20).length, dropped: gaps.filter((x) => x > 34).length,
    moved_frames: g.moves, still_frames: g.still, longest_stall: Math.round(g.stall), input_to_frame: probeQuantiles(g.lates),
    long_frames: g.loaf.slice(0, 8), panel_rebuilt: g.mutations, outline_redrawn: ScrollProbe.renders - g.renders0 };
  fetch("/api/diag/scroll", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(summary) }).catch(() => {});
}
// 2026-12-30: what scrolls is measured, whatever it is; a list with a search box had its frame measured, which
// never moves, so the list that stood still for 100 ms at a time was not told from one that kept up.
function wheelScroller(el, dy) {
  for (; el && el !== document.documentElement; el = el.parentElement) {
    if (el.scrollHeight > el.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(el).overflowY)
      && (dy > 0 ? el.scrollTop + el.clientHeight < el.scrollHeight - 1 : el.scrollTop > 0)) return el;
  }
  return null;
}
document.addEventListener("wheel", (e) => {
  let g = ScrollProbe.on;
  const panel = g && g.panel.contains(e.target) ? g.panel : wheelScroller(e.target, e.deltaY);
  if (!panel) return;
  if (!g || g.panel !== panel) {
    if (g) finishProbe(g);
    g = ScrollProbe.on = { panel, kind: [panel.id && "#" + panel.id, ...panel.classList].filter((c) => c && c !== "float" && c !== "in").join(" "), t0: e.timeStamp,
      wheels: [], frames: [], lates: [], loaf: [], moves: 0, still: 0, last: panel.scrollTop, stall: 0, moved: 0, mutations: 0, renders0: ScrollProbe.renders };
    const tick = (now) => {
      if (ScrollProbe.on !== g) return;
      g.frames.push(now);
      const top = g.panel.scrollTop;
      if (top !== g.last) {   // the longest it stood still while the wheel kept turning
        if (g.moved && g.wheels.length && now - g.lastWheel < 60) g.stall = Math.max(g.stall, now - g.moved);
        g.moved = now;
        g.moves++;
      } else g.still++;
      g.last = top;
      g.raf = requestAnimationFrame(tick);
    };
    g.raf = requestAnimationFrame(tick);
    try {
      g.obs = new PerformanceObserver((l) => l.getEntries().forEach((x) => g.loaf.push({ ms: Math.round(x.duration),
        scripts: (x.scripts || []).slice(0, 3).map((s) => `${s.invoker || "?"} ${Math.round(s.duration)}ms`) })));
      g.obs.observe({ type: "long-animation-frame" });
    } catch { /* not every engine reports long frames */ }
    g.mo = new MutationObserver((m) => { g.mutations += m.length; });
    g.mo.observe(panel, { childList: true, subtree: true });
  }
  const ts = e.timeStamp;
  g.lastWheel = ts;
  g.wheels.push([Math.round(ts - g.t0), Math.round(e.deltaY * 10) / 10, e.deltaMode]);
  requestAnimationFrame((now) => g.lates.push(now - ts));
  clearTimeout(g.timer);
  g.timer = setTimeout(() => finishProbe(g), 600);
}, { passive: true, capture: true });

// A link to another site opens in the computer's own browser, never in this window: followed here, it
// would replace Resume Studio with the site (a long blank, then the page, and no way back but restarting).
// One handler for every link, so a link added anywhere later can't forget it.
function externalLink(e) {
  const a = e.target.closest && e.target.closest("a[href]");
  if (!a || e.defaultPrevented || (e.type === "auxclick" && e.button !== 1)) return;
  let url;
  try { url = new URL(a.getAttribute("href"), location.href); } catch (err) { return; }
  if (!/^https?:$/.test(url.protocol) || url.origin === location.origin) return;
  e.preventDefault();
  e.stopPropagation();   // a link's own onclick would open it a second time
  api("POST", "/api/open", { url: url.href }).catch((err) => toast(err.message));
}
document.addEventListener("click", externalLink, true);
document.addEventListener("auxclick", externalLink, true);
window.addEventListener("resize", closeFloat);
window.addEventListener("blur", closeFloat);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && Float.cur) {
    e.stopPropagation();
    const a = Float.cur.anchor;
    closeFloat();
    if (a.focus) a.focus();
    return;
  }
  // a menu opened with the mouse leaves the focus where it was: the arrows go into it
  const f = Float.cur;
  if (f && f.menu && ["ArrowDown", "ArrowUp"].includes(e.key) && !f.panel.contains(document.activeElement)) {
    e.stopPropagation();
    menuKeys(e, f.panel, MENU_ITEMS);
  }
}, true);
// opened with the keyboard, a menu takes the focus at once; with the mouse it doesn't (a text keeps its caret)
let byKeys = false;
document.addEventListener("keydown", () => { byKeys = true; }, true);
document.addEventListener("pointerdown", () => { byKeys = false; }, true);

// ---- menus: [{label, icon, onClick, danger, disabled, hint, tip}] | "sep" | {header} ----
const MENU_ITEMS = "[role=menuitem]:not(:disabled)";
function menuPanel(items, { cls = "" } = {}) {
  const panel = h("div", { class: "menu " + cls, role: "menu" });
  for (const it of items) {
    if (!it) continue;
    if (it === "sep") { panel.append(h("div", { class: "menu-sep", role: "separator" })); continue; }
    if (it.header) { panel.append(h("div", { class: "menu-head" }, it.header)); continue; }
    panel.append(h("button", {
      type: "button", role: "menuitem", class: "menu-item" + (it.danger ? " danger" : ""), disabled: it.disabled,
      title: it.tip, onpointerdown: it.keepFocus ? (e) => e.preventDefault() : null,
      onclick: () => {   // the focus goes back to what opened the menu, unless the item takes it elsewhere
        const a = Float.cur && Float.cur.panel === panel && panel.contains(document.activeElement) ? Float.cur.anchor : null;
        closeFloat();
        if (a && a.focus) a.focus({ preventScroll: true });
        it.onClick();
      },
    }, it.icon ? icon(it.icon) : h("span", { class: "i-pad" }), h("span", { class: "mi-label" }, it.label), it.hint && h("span", { class: "mi-hint" }, it.hint)));
  }
  panel.addEventListener("keydown", (e) => menuKeys(e, panel, MENU_ITEMS));
  return panel;
}
function openMenu(anchor, items, opts = {}) {
  const panel = menuPanel(items, opts);
  const f = openFloat(anchor, panel, { minWidth: 160, ...opts, focus: opts.focusFirst || byKeys ? panel.querySelector(MENU_ITEMS) : null });
  f.menu = true;
  return f;
}
function menuKeys(e, panel, sel) {
  const items = [...panel.querySelectorAll(sel)];
  if (!items.length) return;
  const i = items.indexOf(document.activeElement);
  if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length].focus(); }
  else if (e.key === "ArrowUp") { e.preventDefault(); items[i < 0 ? items.length - 1 : (i - 1 + items.length) % items.length].focus(); }
  else if (e.key === "Home") { e.preventDefault(); items[0].focus(); }
  else if (e.key === "End") { e.preventDefault(); items[items.length - 1].focus(); }
  else if (e.key === "Tab") leaveFloat();
}
// Tab goes on from what opened the panel, not from the end of the page, where the panel is
function leaveFloat() {
  const f = Float.cur, a = f && f.panel.contains(document.activeElement) ? f.anchor : null;
  closeFloat();
  if (a && a.focus) a.focus({ preventScroll: true });
}

// ================================================================ dialogs: the focus stays inside, and goes back
// Every dialog is a layer in #modal-root, whichever file opens it. While one is open Tab goes round inside the topmost
// one; closed, the focus is again where it was (what a menu opened from counts for its item). WAI-ARIA dialog pattern.
const FOCUSABLE = "a[href], button, input, textarea, select, summary, [tabindex]";
// the button, link or fold of the open dialog that a key was pressed on. One of the page behind it does not count: the
// focus can still be there for a moment, and Enter pressed that one while the dialog stayed (CI, 2026-12-24)
const dialogButton = (e) => { const b = e.target.closest && e.target.closest("button, a, summary"), top = topDialog(); return b && top && top.contains(b) ? b : null; };
const topDialog = () => { const r = $("#modal-root"); return r ? r.lastElementChild : null; };
function initDialogs() {
  const root = $("#modal-root"), backs = new Map();
  let last = null;
  const spot = (el) => ({ el, parts: spotOf(el, document.body) });
  // the top bar stays in sight above a dialog; its buttons wait, and a press on one is a press beside the dialog
  let held = false;
  const bar = $(".topbar");
  bar.addEventListener("mousedown", (e) => {
    const top = topDialog();
    held = !!top;
    if (!top || (document.documentElement.classList.contains("own-titlebar") && !e.target.closest("button, a, input, [role=button]"))) return;   // the empty bar drags the window
    e.preventDefault(); e.stopPropagation();
    top.dispatchEvent(new MouseEvent("mousedown", { detail: e.detail }));
  }, true);
  bar.addEventListener("click", (e) => { if (held || topDialog()) { e.preventDefault(); e.stopPropagation(); } held = false; }, true);
  document.addEventListener("focusin", (e) => {
    const f = Float.cur, layer = [...root.children].find((x) => x.contains(e.target));
    if (layer && !backs.has(layer)) return;   // the new dialog's own first focus: what was before it is asked for next
    const el = f && f.panel.contains(e.target) ? f.anchor : e.target;
    if (el instanceof Element) last = spot(el);
  });
  const back = (b) => {
    if (!b || (document.activeElement && document.activeElement !== document.body)) return;
    let el = b.el;
    if (!el.isConnected) {   // drawn anew meanwhile: its place, when only one is like it
      const all = [...document.querySelectorAll(el.tagName)].filter((x) => atSpot(x, document.body, b.parts));
      el = all.length === 1 ? all[0] : null;
    }
    if (el) el.focus({ preventScroll: true });
  };
  new MutationObserver((muts) => {
    let gone = null;
    for (const m of muts) for (const n of m.removedNodes) if (backs.has(n)) { gone = gone || backs.get(n); backs.delete(n); }
    for (const n of root.children) {
      if (backs.has(n)) continue;
      backs.set(n, gone && !(last && last.el.isConnected) ? gone : last);
      setTimeout(() => {   // a dialog that focuses nothing itself takes the focus as a whole
        const box = n.querySelector("[role=dialog]") || n;
        if (!n.isConnected || topDialog() !== n || n.contains(document.activeElement) || Float.cur) return;
        box.tabIndex = -1;
        box.focus({ preventScroll: true });
      }, 0);
    }
    if (gone) back(gone);
  }).observe(root, { childList: true });
  document.addEventListener("keydown", (e) => {
    const top = e.key === "Tab" && topDialog();
    if (!top || (Float.cur && Float.cur.panel.contains(document.activeElement))) return;
    const all = [...top.querySelectorAll(FOCUSABLE)].filter((x) => !x.disabled && x.tabIndex >= 0 && x.getClientRects().length);
    if (!all.length) { e.preventDefault(); return; }
    const a = document.activeElement, at = all.indexOf(a), inside = top.contains(a);
    if (e.shiftKey ? at === 0 || !inside || (at < 0 && a.matches("[role=dialog]")) : at === all.length - 1 || !inside) {
      e.preventDefault();
      all[e.shiftKey ? all.length - 1 : 0].focus();
    }
  }, true);
}

// tabs: the arrows go along the row, Enter or Space opens the one reached
document.addEventListener("keydown", (e) => {
  const tab = e.target.closest && e.target.closest("[role=tab]"), row = tab && tab.closest("[role=tablist]");
  if (!row || e.ctrlKey || e.altKey || e.metaKey || e.defaultPrevented || e.target !== tab) return;
  stepTo(e, [...row.querySelectorAll("[role=tab]")].filter((x) => !x.disabled && x.getClientRects().length), tab, false);
});
// Left / Right (and Up / Down), Home and End along a row of buttons; the one reached, or null
function stepTo(e, all, from, upDown = true) {
  const i = all.indexOf(from), n = all.length;
  const to = e.key === "ArrowRight" || (upDown && e.key === "ArrowDown") ? (i + 1) % n : e.key === "ArrowLeft" || (upDown && e.key === "ArrowUp") ? (i - 1 + n) % n
    : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
  if (to < 0) return null;
  e.preventDefault();
  all[to].focus();
  return all[to];
}

// ================================================================ select
// uiSelect({id, options: [{value, label, hint, desc, group, disabled, mark}], value, onChange,
//           placeholder, cls, title, label, place, align, within, marks})
// `marks`: the slot left of each option shows its `mark` (a state, as a small sign) instead of a tick; the chosen
// one is still coloured, and the trigger shows the chosen one's mark before its label.
// The trigger is a <button>: `el.dataset.value` mirrors the value for tests and CSS.
function uiSelect(o) {
  let opts = o.options || [], val = o.value ?? null, open = false;
  const lab = h("span", { class: "sel-label" });
  const slot = o.marks ? h("span", { class: "sel-mark" }) : null;
  const btn = h("button", { type: "button", class: "select " + (o.cls || ""), id: o.id, "aria-haspopup": "listbox",
    "aria-expanded": "false", "aria-label": o.label, title: o.title }, slot, lab, icon("chev"));
  const same = (a, b) => (a ?? null) === (b ?? null);
  const paint = () => {
    const cur = opts.find((x) => same(x.value, val));
    // a value of the user's own (o.create) shows as it is
    const own = !cur && o.create && val != null && val !== "";
    lab.textContent = cur ? (cur.short || cur.label) : own ? String(val) : (o.placeholder || t("Choose…"));
    lab.classList.toggle("ph", !cur && !own);
    if (slot) slot.replaceChildren(cur && cur.mark ? cur.mark() : "");
    btn.dataset.value = val ?? "";
  };
  const choose = (v) => {
    closeFloat();
    btn.focus({ preventScroll: true });
    if (same(v, val)) return;
    val = v;
    paint();
    if (o.onChange) o.onChange(v);
  };
  let shown = null;   // the open list, filled again when the options change under it (a chat's state, say)
  const fill = (list) => {
    const focused = document.activeElement && list.contains(document.activeElement) ? document.activeElement.dataset.value : null;
    list.querySelectorAll(".lb-group, .lb-opt").forEach((x) => x.remove());
    let group = undefined, active = null;
    for (const x of opts) {
      if (x.group !== group) { group = x.group; if (group) list.append(h("div", { class: "lb-group" }, group)); }
      const sel = same(x.value, val);
      const item = h("button", { type: "button", role: "option", class: "lb-opt" + (sel ? " on" : ""), "aria-selected": String(sel),
        "data-value": x.value ?? "", disabled: x.disabled, title: x.tip, onclick: () => choose(x.value) },
        h("span", { class: "lb-check" + (o.marks ? " lead" : "") }, o.marks ? (x.mark ? x.mark() : null) : sel ? icon("check") : null),
        h("span", { class: "lb-main" }, h("span", { class: "lb-label" }, x.label), x.desc && h("span", { class: "lb-desc" }, x.desc)),
        x.hint && h("span", { class: "lb-hint" + (x.hintClass ? " " + x.hintClass : "") }, x.hint));
      if (sel) active = item;
      list.append(item);
      if (focused != null && String(x.value ?? "") === focused) item.focus({ preventScroll: true });
    }
    return active;
  };
  let refill = null;   // the open search list, drawn again
  const show = () => ((typeof o.search === "function" ? o.search(opts) : o.search) ? showSearch() : showList());
  // `search`: a box over the list narrows it by what is typed (label, desc, `find`); the list is still all there
  // to click. `create`: what was typed can be kept as it is when the list doesn't have it (`createLabel`).
  const showSearch = () => {
    const input = h("input", { type: "text", class: "sel-search-in", spellcheck: "false", autocomplete: "off", role: "combobox",
      "aria-expanded": "true", "aria-autocomplete": "list", "aria-label": o.label || "", placeholder: o.searchPlaceholder || t("Search") });
    const list = h("div", { class: "listbox sel-search-list", role: "listbox", "aria-label": o.label || "" });
    const panel = h("div", { class: "sel-search" + (o.menuCls ? " " + o.menuCls : "") }, h("div", { class: "sel-search-box" }, icon("search"), input), list);
    shown = null;
    let found = [], active = 0, more = new Map(), asked = 0;
    const text = (x) => [x.label, x.desc, x.find].filter(Boolean).join(" ").toLowerCase();
    const paintList = () => {
      const q = input.value.trim().toLowerCase();
      found = !q ? opts.filter((x) => !x.disabled) : opts.filter((x) => !x.disabled && (text(x).includes(q) || more.has(x.value)))
        // a name that starts with what was typed first (日 is 日本 before 尼日利亚), the list's order otherwise
        .map((x, i) => [x, String(x.label).toLowerCase().startsWith(q) ? 0 : 1, i]).sort((a, b) => a[1] - b[1] || a[2] - b[2]).map((a) => a[0]);
      // kept as typed only when the list has nothing like it: a listed one is never saved misspelt
      const free = o.create && input.value.trim() && !found.length;
      if (free) found.push({ value: input.value.trim(), label: (o.createLabel || ((s) => t("Use “{name}”", { name: s })))(input.value.trim()), created: true });
      if (q && !found.length) active = -1; else active = Math.max(0, Math.min(active, found.length - 1));
      let group;
      const nodes = [];
      const waiting = asked > 0 && !found.length;   // still looking further (searchMore): not "nothing" yet
      found.forEach((x, i) => {
        const g = q ? undefined : x.group;   // narrowed, the matches are one list in the order they matter
        if (g !== group) { group = g; if (g) nodes.push(h("div", { class: "lb-group" }, g)); }
        const sel = !x.created && same(x.value, val);
        const desc = (q && more.get(x.value)) || x.desc;
        nodes.push(h("button", { type: "button", role: "option", tabindex: "-1", "data-value": x.value ?? "", title: x.tip,
          class: "lb-opt" + (sel ? " on" : "") + (i === active ? " sel-hl" : "") + (x.created ? " sel-create" : ""), "aria-selected": String(i === active),
          onmousedown: (e) => e.preventDefault(), onclick: () => choose(x.value) },
        h("span", { class: "lb-check" + (o.marks || x.created ? " lead" : "") }, x.created ? icon("plus") : o.marks ? (x.mark ? x.mark() : null) : sel ? icon("check") : null),
        h("span", { class: "lb-main" }, h("span", { class: "lb-label" }, x.label), desc && h("span", { class: "lb-desc" }, desc)),
        x.hint && h("span", { class: "lb-hint" + (x.hintClass ? " " + x.hintClass : "") }, x.hint)));
      });
      if (!found.some((x) => !x.created)) nodes.unshift(h("div", { class: "sel-search-none" }, waiting ? t("Searching…") : o.emptyText || t("Nothing matches")));
      list.replaceChildren(...nodes);
      const act = list.querySelector(".lb-opt.sel-hl");
      if (act) act.scrollIntoView({ block: "nearest" });
    };
    // `searchMore(text)`: what the list alone can't tell (the messages inside a chat), as {value: the line found};
    // asked once the typing pauses, and an answer to an earlier text is dropped
    let pause = 0, turn = 0;
    const lookFurther = () => {
      const q = input.value.trim(), mine = ++turn;
      clearTimeout(pause);
      more = new Map();
      asked = 0;
      if (!o.searchMore || q.length < (o.searchMoreMin || 1)) return;
      asked = 1;
      pause = setTimeout(async () => {
        let hit = {};
        try { hit = await o.searchMore(q); } catch (_) { /* the names are still searched */ }
        if (mine !== turn || !input.isConnected) return;
        more = new Map(Object.entries(hit));
        asked = 0;
        paintList();
        if (Float.cur && Float.cur.panel === panel) placeFloat(Float.cur);
      }, 180);
    };
    input.addEventListener("input", () => { active = 0; lookFurther(); paintList(); });
    refill = () => { if (input.isConnected) paintList(); };
    input.addEventListener("keydown", (e) => {
      const n = found.length;
      if (e.key === "ArrowDown" && n) { e.preventDefault(); active = (active + 1) % n; paintList(); }
      else if (e.key === "ArrowUp" && n) { e.preventDefault(); active = (active - 1 + n) % n; paintList(); }
      else if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); if (found[active]) choose(found[active].value); }
      else if (e.key === "Tab") leaveFloat();
    });
    // open on the chosen one
    const at = opts.filter((x) => !x.disabled).findIndex((x) => same(x.value, val));
    active = at < 0 ? 0 : at;
    paintList();
    open = true;
    openFloat(btn, panel, { place: o.place, align: o.align, minWidth: "anchor", within: o.within, hold: true, onClose: () => { open = false; refill = null; }, focus: input });
    const act = list.querySelector(".lb-opt.sel-hl");
    if (act) act.scrollIntoView({ block: "center" });
  };
  const showList = () => {
    const list = h("div", { class: "listbox", role: "listbox", "aria-label": o.label || "" });
    const active = fill(list);
    shown = list;
    let typed = "", typedAt = 0;
    list.addEventListener("keydown", (e) => {
      if (e.key.length === 1 && !e.ctrlKey && !e.metaKey) {
        typed = (Date.now() - typedAt > 700 ? "" : typed) + e.key.toLowerCase();
        typedAt = Date.now();
        const hit = [...list.querySelectorAll(".lb-opt:not(:disabled)")].find((b) => b.textContent.toLowerCase().startsWith(typed));
        if (hit) hit.focus();
        return;
      }
      menuKeys(e, list, ".lb-opt:not(:disabled)");
    });
    open = true;
    openFloat(btn, list, { place: o.place, align: o.align, minWidth: "anchor", within: o.within,
      onClose: () => { open = false; shown = null; }, focus: active || list.querySelector(".lb-opt:not(:disabled)") });
  };
  btn.addEventListener("click", () => (open ? closeFloat() : show()));
  btn.addEventListener("keydown", (e) => {
    if (["ArrowDown", "ArrowUp"].includes(e.key)) { e.preventDefault(); show(); }
  });
  paint();
  const api = {
    el: btn,
    get value() { return val; },
    set value(v) { val = v; paint(); },
    setOptions(next, v) { opts = next; if (v !== undefined) val = v; paint(); if (open && shown) fill(shown); else if (open && refill) refill(); },
    set disabled(d) { btn.disabled = !!d; },
  };
  btn._select = api;
  return api;
}

// ---- segmented control: [{value, label, tip}] ----
// The control shows the pick itself the moment it is clicked, so a caller that only records the value
// (a dialog waiting for Done) needs no repaint; callers that repaint simply replace it.
function uiSeg(options, value, onChange, { cls = "", disabled = false, label = "" } = {}) {
  let cur = value;
  const btns = options.map((x) => h("button", { type: "button", role: "radio",
    disabled, title: x.tip, "data-value": x.value,
    onclick: () => {
      if (x.value === cur) return;
      cur = x.value;
      paint();
      onChange(x.value);
    } }, x.label));
  // one stop for Tab, the chosen one; the arrows choose the next, as in any radio group
  const paint = () => btns.forEach((b, i) => {
    const on = options[i].value === cur;
    b.classList.toggle("on", on);
    b.setAttribute("aria-checked", String(on));
    b.tabIndex = on || (i === 0 && !options.some((x) => x.value === cur)) ? 0 : -1;
  });
  paint();
  return h("div", { class: "seg " + cls, role: "radiogroup", "aria-label": label,
    onkeydown: (e) => {
      if (e.ctrlKey || e.altKey || e.metaKey) return;
      const to = stepTo(e, btns.filter((b) => !b.disabled), e.target);
      if (!to) return;
      const row = e.currentTarget.parentElement;
      to.click();
      if (to.isConnected || document.activeElement !== document.body) return;
      // the pick drew its part of the page anew: the same button there takes the focus
      const again = [...((row && row.isConnected ? row : document).querySelectorAll(`.seg [data-value="${CSS.escape(to.dataset.value)}"]`))]
        .find((b) => b.closest(".seg").getAttribute("aria-label") === label);
      if (again) again.focus({ preventScroll: true });
    } }, btns);
}

// ================================================================ colour picker
const SWATCHES = [
  ["1F4E79", "Deep sea blue (default)"], ["2A4B8D", "Ink blue"], ["1D3557", "Midnight blue"], ["0F5257", "Dark teal"],
  ["1E5631", "Pine green"], ["4A5D23", "Olive"], ["7A1F2B", "Wine red"], ["8C2F1B", "Brick red"],
  ["5B2A86", "Dark purple"], ["6B4E16", "Bronze"], ["3A3F47", "Graphite"], ["111111", "Black"],
];
function colorField({ value, onChange, onReset, isDefault }) {
  const norm = (v) => String(v || "").replace("#", "").toUpperCase();
  const chip = h("span", { class: "swatch" });
  const text = h("span", { class: "cf-hex" });
  const btn = h("button", { type: "button", class: "color-field", id: "ctl-accent", "aria-haspopup": "dialog" }, chip, text, icon("chev"));
  const paint = (v) => { chip.style.background = "#" + norm(v); text.textContent = "#" + norm(v); btn.dataset.value = norm(v); };
  paint(value);
  btn.addEventListener("click", () => {
    const cur = norm(btn.dataset.value);
    const hex = h("input", { class: "cp-hex", value: "#" + cur, spellcheck: "false", maxlength: "7", "aria-label": t("Hex colour") });
    const commit = () => {
      const v = norm(hex.value);
      if (!/^[0-9A-F]{6}$/.test(v)) { hex.classList.add("bad"); return; }
      closeFloat(); paint(v); onChange(v);
    };
    hex.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); commit(); } });
    hex.addEventListener("input", () => {
      hex.classList.remove("bad");
      const v = norm(hex.value);
      if (/^[0-9A-F]{6}$/.test(v)) preview.style.background = "#" + v;
    });
    const preview = h("span", { class: "cp-preview", style: `background:#${cur}` });
    const panel = h("div", { class: "color-pop", role: "dialog", "aria-label": t("Accent colour") },
      h("div", { class: "cp-grid" }, SWATCHES.map(([c, name]) => h("button", {
        type: "button", class: "cp-sw" + (c === cur ? " on" : ""), style: `--c:#${c}`, title: `${t(name)} #${c}`, "aria-label": t(name),
        onclick: () => { closeFloat(); paint(c); onChange(c); } }))),
      h("div", { class: "cp-row" }, preview, hex, h("button", { type: "button", class: "btn sm", onclick: commit }, t("Apply"))),
      onReset && h("button", { type: "button", class: "cp-reset", disabled: isDefault && isDefault(), onclick: () => { closeFloat(); onReset(); } }, icon("undo"), t("Back to the template's colour")));
    openFloat(btn, panel, { focus: panel.querySelector(".cp-sw.on") || hex });
  });
  return { el: btn, set value(v) { paint(v); } };
}

// ================================================================ text context menu
// The app window has no native right-click menu, so text fields get this one.
function initContextMenu() {
  document.addEventListener("contextmenu", (e) => {
    const field = e.target.closest("input:not([type=range]):not([type=checkbox]), textarea");
    const selected = String(getSelection() || "");
    const hasFieldSel = field && field.selectionStart !== field.selectionEnd;
    if (!field && !selected) return;
    e.preventDefault();
    const ro = field && (field.readOnly || field.disabled);
    const back = () => { if (field && document.activeElement !== field) field.focus({ preventScroll: true }); };   // opened by the keyboard, the menu had the focus
    const items = [
      field && { label: t("Cut"), icon: "scissors", hint: "Ctrl+X", disabled: ro || !hasFieldSel, keepFocus: true, onClick: () => { back(); document.execCommand("cut"); } },
      { label: t("Copy"), icon: "copy", hint: "Ctrl+C", disabled: field ? !hasFieldSel : !selected, keepFocus: true, onClick: () => { back(); document.execCommand("copy"); } },
      field && { label: t("Paste"), icon: "clipboard", hint: "Ctrl+V", disabled: ro, keepFocus: true, onClick: () => pasteInto(field) },
      field && "sep",
      field && { label: t("Select all"), icon: "selectAll", hint: "Ctrl+A", keepFocus: true, onClick: () => { field.focus(); field.select(); } },
    ];
    openMenu({ ...pointAnchor(e.clientX, e.clientY), focus: back }, items);
  });
}
async function pasteInto(field) {
  let text = "";
  try { text = (await (await fetch("/api/clipboard")).json()).text || ""; } catch (_) { /* nothing to paste */ }
  if (!text) return;
  field.focus();
  document.execCommand("insertText", false, text); // keeps the field's own undo history
}

// ================================================================ range sliders
// The filled part of the track follows the value (a CSS variable; the thumb and track are styled in CSS).
function syncRange(el) {
  const min = parseFloat(el.min || 0), max = parseFloat(el.max || 100), v = parseFloat(el.value);
  el.style.setProperty("--p", `${((v - min) / (max - min)) * 100}%`);
}
document.addEventListener("input", (e) => { if (e.target.matches && e.target.matches("input[type=range]")) syncRange(e.target); });


// ================================================================ the diff (lines, then words inside a changed line)
const DIFF_CELLS = 400000;   // past this much work, a changed block is shown as replaced without the word marks
function lcsOps(a, b) {
  const n = a.length, m = b.length;
  if (n * m > DIFF_CELLS) return [...a.map((x) => ["del", x]), ...b.map((x) => ["add", x])];
  const w = m + 1, dp = new Uint32Array((n + 1) * w);
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    dp[i * w + j] = a[i] === b[j] ? dp[(i + 1) * w + j + 1] + 1 : Math.max(dp[(i + 1) * w + j], dp[i * w + j + 1]);
  const out = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) { out.push(["same", a[i]]); i++; j++; }
    else if (dp[(i + 1) * w + j] >= dp[i * w + j + 1]) out.push(["del", a[i++]]);
    else out.push(["add", b[j++]]);
  }
  while (i < n) out.push(["del", a[i++]]);
  while (j < m) out.push(["add", b[j++]]);
  return out;
}

// words for Latin scripts, one character each for Chinese, Japanese and Korean
const WORD = /[぀-ヿ㐀-鿿豈-﫿가-힯]|[\p{L}\p{N}_]+|\s+|[^\s\p{L}\p{N}_]/gu;

// a changed line next to its replacement: the words that differ are marked on both
function wordMarks(oldLine, newLine) {
  const ops = lcsOps(oldLine.match(WORD) || [], newLine.match(WORD) || []);
  const same = ops.filter(([k, s]) => k === "same" && s.trim()).reduce((n, [, s]) => n + s.length, 0);
  if (same < 0.4 * Math.max(oldLine.length, newLine.length)) return null;   // hardly alike: a plain replacement
  const side = (kind) => ops.filter(([k]) => k === "same" || k === kind)
    .map(([k, s]) => (k === "same" ? s : h("mark", { class: "w-" + kind }, s)));
  return { del: side("del"), add: side("add") };
}

function diffRows(from, to) {
  const ops = lcsOps(from ? from.split("\n") : [], to ? to.split("\n") : []);
  const rows = [];
  for (let k = 0; k < ops.length;) {
    if (ops[k][0] === "same") { rows.push({ kind: "same", text: ops[k][1] }); k++; continue; }
    const dels = [], adds = [];
    while (k < ops.length && ops[k][0] !== "same") (ops[k][0] === "del" ? dels : adds).push(ops[k++][1]);
    const marks = dels.map((d, x) => (x < adds.length ? wordMarks(d, adds[x]) : null));
    dels.forEach((d, x) => rows.push({ kind: "del", text: d, parts: marks[x] && marks[x].del }));
    adds.forEach((a, x) => rows.push({ kind: "add", text: a, parts: marks[x] && marks[x].add }));
  }
  return rows;
}

const DIFF_CONTEXT = 2;   // unchanged lines kept around a change; longer stretches fold
const DIFF_OPEN = new Set();   // diffs the user unfolded, by key, unless the caller keeps its own set
function diffEl(from, to, key, opened = DIFF_OPEN) {
  const rows = diffRows(from, to);
  const box = h("div", { class: "diff" });
  const near = rows.map((r, x) => r.kind !== "same" ||
    rows.slice(Math.max(0, x - DIFF_CONTEXT), x + DIFF_CONTEXT + 1).some((o) => o.kind !== "same"));
  const line = (r) => h("div", { class: "dl dl-" + r.kind },
    h("span", { class: "dl-sign", "aria-hidden": "true" }, { del: "−", add: "+", same: " " }[r.kind]),
    h("span", { class: "dl-text" }, ...(r.parts || [r.text || " "])));
  const paint = (all) => {
    const out = [];
    for (let x = 0; x < rows.length;) {
      if (all || near[x] || !rows.some((r) => r.kind !== "same")) { out.push(line(rows[x])); x++; continue; }
      let y = x;
      while (y < rows.length && !near[y]) y++;
      if (y - x < 2) { for (; x < y; x++) out.push(line(rows[x])); continue; }
      out.push(h("button", { type: "button", class: "dl dl-fold", onclick: (e) => { e.stopPropagation(); opened.add(key); paint(true); } },
        h("span", { class: "dl-sign" }, "⋯"), h("span", { class: "dl-text" }, t("{n} unchanged line", { n: y - x }, "{n} unchanged lines"))));
      x = y;
    }
    if (!rows.length) out.push(h("div", { class: "dl dl-same" }, h("span", { class: "dl-sign" }, " "), h("span", { class: "dl-text muted" }, t("(empty)"))));
    box.replaceChildren(...out);
  };
  paint(opened.has(key));
  return box;
}
