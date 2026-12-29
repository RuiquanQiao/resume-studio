/* Settings → Appearance: the style of the interface, light or dark, the text size, the language.
   The values are in looks.css (and style.css for `studio`); index.html paints them before the first frame. */
const LOOK_NAMES = () => [
  { id: "notion", name: "Notion", note: t("White page, warm greys, bold titles") },
  { id: "linear", name: "Linear", note: t("Compact and cool, thin outlines, pill tabs") },
  { id: "pi", name: "Pi", note: t("Black on white, nearly square corners") },
  { id: "things", name: "Things", note: t("Airy and round, soft blue") },
  { id: "studio", name: t("Classic"), note: t("Panels floating on grey, the original look") },
];
const LOOK_THEMES = () => [
  { value: "system", label: t("Follow the system"), icon: "monitor" }, { value: "light", label: t("Light"), icon: "sun" },
  { value: "dark", label: t("Dark"), icon: "moon" }, { value: "sepia", label: t("Warm yellow"), icon: "coffee" },
  { value: "mint", label: t("Pale green"), icon: "leaf" }];

// the window's own buttons are painted by Windows' side of the window: it is told the header's colours
function tellWindowColors() {
  if (!document.documentElement.classList.contains("own-titlebar")) return Promise.resolve();
  const bar = getComputedStyle($(".topbar"));
  const num = (css) => { const [r, g, b] = (css.match(/[\d.]+/g) || [0, 0, 0]).map(Number); return (Math.round(r) << 16) | (Math.round(g) << 8) | Math.round(b); };
  return api("POST", "/api/window-colors", { bg: num(bar.backgroundColor), fg: num(bar.color) }).catch(() => {});
}
function wearLook(pick) {
  const sized = pick && pick.text && pick.text !== LOOK.text;
  // all of it at once: with their transitions, some controls would still be dark on a page already light
  const root = document.documentElement;
  root.classList.add("changing-look");
  paintLook(pick);
  void getComputedStyle(document.body).color;
  root.classList.remove("changing-look");
  tellWindowColors();
  fitWsSwitch();   // the names take another width
  // a table's columns are as wide as its text needs: drawn again for another size (dbview.js dbvTextScale)
  if (sized && typeof W !== "undefined" && W.ws === "fill") paintHunt();
}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (LOOK.theme === "system") wearLook(); });

// worn at once, then kept; refused, the window goes back to what it wore
let lookSaves = Promise.resolve();
function pickLook(pick) {
  const was = Object.fromEntries(Object.keys(pick).map((k) => [k, LOOK[k]]));
  wearLook(pick);
  lookSaves = lookSaves.then(() => api("PUT", "/api/prefs", pick)).catch((e) => {
    if (Object.keys(pick).every((k) => LOOK[k] === pick[k])) wearLook(was);
    repaintSettings();
    toast(t("Save failed: {error}", { error: e.message }), { warn: true });
  });
}

// the window in miniature, wearing one style in the light or dark now in use: the top bar, the chat, the entries, the page
function lookSample(id) {
  const bar = (w, cls = "") => h("i", { class: "lk-bar " + cls, style: `width:${w}%` });
  return h("span", { class: "lk-sample", "data-look": id, "data-theme": document.documentElement.dataset.theme, "aria-hidden": "true" },
    h("span", { class: "lk-top" }, h("i", { class: "lk-tab on" }), h("i", { class: "lk-tab" }), h("i", { class: "lk-tab" }), h("i", { class: "lk-btn" })),
    h("span", { class: "lk-panes" },
      h("span", { class: "lk-pane lk-chat" }, h("i", { class: "lk-said" }), bar(90), bar(70), bar(80), h("i", { class: "lk-box" })),
      h("span", { class: "lk-pane lk-doc" }, bar(46, "lk-h"), [64, 52].map((w) => h("span", { class: "lk-card" }, bar(w, "lk-strong"), bar(88)))),
      h("span", { class: "lk-pane lk-prev" }, h("span", { class: "lk-page" }, [40, 100, 84, 96, 60].map((w) => bar(w))))));
}

// one choice out of several, each always in sight: a radio group (arrows move, one stop for Tab)
function radioGroup(label, options, value, onPick, draw, cls) {
  const go = (e, i) => {
    const d = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!d) return;
    e.preventDefault();
    const to = options[(i + d + options.length) % options.length];
    onPick(to.value);
    const b = box.isConnected ? box.querySelector(`[data-value="${CSS.escape(to.value)}"]`) : $(`.modal.settings [data-value="${CSS.escape(to.value)}"]`);
    if (b) b.focus();
  };
  const some = options.some((o) => o.value === value);
  const box = h("div", { class: cls, role: "radiogroup", "aria-label": label }, options.map((o, i) =>
    h("button", { type: "button", role: "radio", class: o.cls || "", "aria-checked": String(o.value === value), "data-value": o.value,
      tabindex: o.value === value || (!some && !i) ? "0" : "-1", onclick: () => { if (o.value !== value) onPick(o.value); }, onkeydown: (e) => go(e, i) }, draw(o))));
  return box;
}

function lookPage(repaint) {
  const pick = (p) => { pickLook(p); repaint(); };
  return [
    setGroup(t("Style"), t("Changes the look only: your data and every feature stay the same. Notion, Linear, Pi and Things are modelled on the public pages of those products and are not affiliated with them."),
      radioGroup(t("Style"), LOOK_NAMES().map((x) => ({ ...x, value: x.id })), LOOK.look, (look) => pick({ look }),
        (o) => [lookSample(o.id), h("span", { class: "lk-name" }, h("span", { class: "set-dot" }), o.name), h("span", { class: "lk-note" }, o.note)], "lk-grid")),
    setGroup(t("Light and dark"), "",
      radioGroup(t("Light and dark"), LOOK_THEMES(), LOOK.theme, (theme) => pick({ theme }), (o) => [icon(o.icon), h("span", null, o.label)], "set-chips")),
    setRow(t("Text size"), "", uiSeg([{ value: "sm", label: t("Smaller") }, { value: "md", label: t("Standard") }, { value: "lg", label: t("Larger") }], LOOK.text,
      (text) => pick({ text }), { label: t("Text size") })),
    setRow(t("App language"), t("The window reloads to show another language"), uiLangPicker()),
  ];
}
