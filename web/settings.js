/* Settings (the gear in the top bar, Ctrl+,): one page at a time, picked on the left. They belong to this computer
   (<skill>/.local/prefs.json), not to the resume. Every pick takes effect at once and is saved: there is no button to
   press after it. A pick waits in its `pending…` until the server has it (settingsSave); refused, it is let go and
   the page shows what holds. */
let closeSettings = () => {};
let settingsAt = "look";          // the page shown last, until the window closes
let repaintSettings = () => {};   // draws the page in front again, keeping the focus

const SETTINGS_PAGES = () => [
  { id: "look", icon: "palette", label: t("Appearance and language"), draw: lookPage },
  { id: "ai", icon: "sparkle", label: t("AI assistant"), draw: () => [agentSettingsField(), aiNewChatField()] },
  { id: "apply", icon: "briefcase", label: t("Applying"), draw: () => [trackerField()] },
  { id: "plugins", icon: "apps", label: t("Plugins"), draw: () => [pluginsSettingsField()] },
  { id: "data", icon: "database", label: t("Data"), draw: dataPage },
];

// ---- the parts every page is made of
const setText = (label, hint) => h("span", { class: "set-text" }, h("span", { class: "set-label" }, label), hint && h("span", { class: "hint" }, hint));
const setRow = (label, hint, control) => h("div", { class: "set-row" }, setText(label, hint), h("div", { class: "set-control" }, control));
const setGroup = (label, hint, ...body) => h("section", { class: "set-group" }, setText(label, hint), ...body);
// on or off: the whole line is the switch
function setSwitch(on, onFlip, label, hint, attrs = {}) {
  return h("button", { type: "button", role: "switch", "aria-checked": String(!!on), ...attrs, class: "set-switch " + (attrs.class || ""), onclick: onFlip },
    h("span", { class: "set-text" }, h("span", { class: "set-label" }, label), ...[].concat(hint || []).map((x) => typeof x === "string" ? h("span", { class: "hint" }, x) : x)),
    h("span", { class: "switch", "aria-hidden": "true" }));
}

let settingsSaves = Promise.resolve();
function settingsSave() {
  settingsSaves = settingsSaves.then(async () => {
    try { for (const send of [applyAgentSetting, applyAiNewChat, applyJobsSettings, applyTracker, applyPlugins]) await send(); }
    catch (e) {
      for (const k of Object.keys(jobsPending)) delete jobsPending[k];
      pendingTracker = pendingDaily = pendingAgentSetting = pendingAiNewChat = undefined;
      pendingPlugins = {};
      toast(t("Save failed: {error}", { error: e.message }), { warn: true });
    }
    repaintSettings();
  });
  return settingsSaves;
}

// `at`: a page's id, or "jobs" for career-ops' own page under Plugins; anything else opens the page shown last
function openSettings(at) {
  const root = $("#modal-root");
  if (root.firstChild) return;
  const jobs = at === "jobs", pages = SETTINGS_PAGES();
  if (jobs) at = "plugins";
  if (pages.some((p) => p.id === at)) settingsAt = at;
  const main = h("div", { class: "settings-main" }), body = h("div", { class: "settings-body", tabindex: "-1" }, main);
  const nav = h("nav", { class: "settings-nav", "aria-label": t("Settings") });
  const close = () => {
    closeSettings = repaintSettings = () => {};
    root.replaceChildren();
    document.removeEventListener("keydown", onKey);
    $("#settings-btn").focus();
  };
  // bubble phase: an open dropdown takes Escape first (it stops the event in the capture phase); a plugin's own
  // page goes back to the list first, as its Back button does
  const onKey = (e) => { if (e.key !== "Escape") return; const sub = $(".settings-sub", root); if (sub && sub.back) sub.back(); else close(); };
  const draw = () => {
    const page = pages.find((p) => p.id === settingsAt);
    nav.replaceChildren(...pages.map((p) => h("button", { type: "button", "data-page": p.id, "aria-current": p === page ? "page" : null, onclick: () => show(p.id) },
      icon(p.icon), h("span", null, p.label))));
    main.dataset.page = page.id;
    main.replaceChildren(...page.draw(() => keepFocus(main, draw)));
  };
  const show = (id) => {
    const sub = $(".settings-sub", body);
    if (id === settingsAt && !sub) return;
    if (sub) sub.remove();
    main.classList.remove("hidden");
    settingsAt = id;
    keepFocus(nav, draw);
    body.scrollTop = 0;
  };
  closeSettings = close;
  repaintSettings = () => {
    const sub = $(".settings-sub", body);
    if (sub) sub.draw();
    const top = body.scrollTop;
    keepFocus(root, draw);
    body.scrollTop = top;
  };
  document.addEventListener("keydown", onKey);
  draw();
  root.replaceChildren(h("div", { class: "modal-back", onmousedown: besideDialog(() => close()) },
    h("div", { class: "modal settings", role: "dialog", "aria-modal": "true", "aria-label": t("Settings") },
      h("div", { class: "settings-head" }, h("h2", null, t("Settings")),
        h("button", { type: "button", class: "btn icon ghost settings-close", title: t("Close"), "aria-label": t("Close"), onclick: close }, icon("x"))),
      nav, body)));
  setTimeout(() => { if (jobs) openPluginPage("career-ops"); else $(".settings-nav [aria-current]", root)?.focus(); }, 0);
}

// The window's own language: the computer's unless the user picks one. The page reloads to speak it, and Settings
// opens again where it was.
function uiLangPicker() {
  const sys = I18N.langs[I18N.system] || I18N.system;
  return uiSelect({ cls: "field-select", label: t("App language"), value: I18N.chosen || null,
    options: [{ value: null, label: t("Follow the computer ({lang})", { lang: sys }) },
      ...Object.entries(I18N.langs).map(([code, name]) => ({ value: code, label: name, hint: code }))],
    onChange: speak }).el;
}
async function speak(code) {
  if (code === (I18N.chosen || null)) return;
  try {
    await saveDraft();
    await ivFlushAll();
    if (ivUnsaved()) { toast(IV.why); repaintSettings(); return; }   // refused: a reload would lose what is typed
    await Promise.all([settingsSaves, lookSaves]);
    await api("PUT", "/api/prefs", { ui_lang: code });
  } catch (e) { toast(t("Save failed: {error}", { error: e.message }), { warn: true }); repaintSettings(); return; }
  store("settingsAt", settingsAt);
  location.reload();
}

// Settings → Data: everything kept of the user's, where it lies and how much there is (resume/storage.py). Each place
// shows the one thing done with it most; the rest is in its menu.
const STORE = { data: null, error: "" };
async function loadStorage() {
  try { STORE.data = await api("GET", "/api/storage"); STORE.error = ""; } catch (e) { STORE.error = e.message; }
  if (settingsAt === "data") repaintSettings();
}
async function storageMove(cancel) {
  try { STORE.data.local.next = (await api("POST", "/api/storage-move", { cancel })).next; } catch (e) { toast(e.message, { warn: true, ms: 6000 }); return; }
  repaintSettings();
}
const revealStore = (part) => api("POST", "/api/storage-reveal", { part }).catch((e) => toast(e.message, { warn: true }));
function storePlace(part, ico, d, change, more) {
  return h("div", { class: "st-place" },
    h("div", { class: "st-head" }, icon(ico), h("span", { class: "st-path" }, d.folder),
      h("button", { type: "button", class: "btn icon ghost", title: t("Show in the file manager"), "aria-label": t("Show in the file manager"), onclick: () => revealStore(part) }, icon("external")),
      change && h("button", { type: "button", class: "btn", onclick: change }, t("Change location…")),
      more && h("button", { type: "button", class: "btn icon ghost", title: t("More"), "aria-label": t("More"), onclick: (e) => openMenu(e.currentTarget, more, { align: "end" }) }, icon("more"))),
    d.rows && h("dl", { class: "st-rows" }, d.rows.flatMap((r) => [h("dt", null, r.name), h("dd", null, mtSize(r.size))])));
}
const storeNote = (text, ...actions) => h("div", { class: "st-note", role: "status" }, icon("alert"), h("span", null, text), ...actions);
function dataPage() {
  const d = STORE.data;
  if (!STORE.asked || STORE.asked !== S.data_path) { STORE.asked = S.data_path; STORE.data = null; loadStorage(); }
  const inApp = t("This folder is inside the app's own folder, where it can be committed or deleted along with the code. Another location is recommended.");
  const data = d ? d.data : { folder: S.data_path.replace(/[\\/][^\\/]*$/, "") };
  return [
    setGroup(t("Your data"), t("Everything you add in Resume Studio is kept in this one folder"),
      storePlace("data", "database", data, () => changeDataFile("move"), [
        { icon: "download", label: t("Export all as a zip…"), onClick: exportData },
        { icon: "folderOpen", label: t("Open another data file…"), onClick: () => changeDataFile("open") },
        { icon: "plus", label: t("New data file…"), onClick: () => changeDataFile("new") }]),
      !d && !STORE.error && h("p", { class: "hint" }, t("Measuring…")),
      STORE.error && storeNote(STORE.error),
      d && d.data.in_app && storeNote(inApp),
      d && d.leftover && storeNote(t("Data of an earlier version is still in the app's folder: {path}", { path: d.leftover }))),
    d && setGroup(t("Settings and sign-ins of this computer"), t("Used on this computer only; not part of an export"),
      storePlace("local", "monitor", d.local, d.local.fixed ? null : () => storageMove(false)),
      d.local.next && storeNote(t("Moves to {path} the next time Resume Studio starts", { path: d.local.next }),
        h("button", { type: "button", class: "btn sm", onclick: () => storageMove(true) }, t("Cancel"))),
      d.local.in_app && !d.local.next && storeNote(inApp)),
    d && d.agents.length && setGroup(t("Conversations kept by the AI assistants"), t("Each assistant also keeps its own copy, in a folder it manages itself; deleting a conversation here deletes that copy too where the assistant allows it"),
      ...d.agents.map((a) => storePlace(a.id, "chat", { folder: a.folder }))),
  ].filter(Boolean);
}
