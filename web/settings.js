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
  return uiSelect({ cls: "field-select", label: t("App language"), menuWidth: 260, value: I18N.chosen || null,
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

function dataPage() {
  return [
    setGroup(t("Data file"), t("Your resume is this file; companies, applications, the plan and chats are in the resume-studio-data folder next to it. The window opens it next time too"),
      h("div", { class: "data-path" }, S.data_path),
      h("div", { class: "row wrap" },
        h("button", { class: "btn", onclick: () => api("POST", "/api/reveal", { path: S.data_path }) }, icon("external"), t("Show in the file manager")),
        h("button", { class: "btn", onclick: () => changeDataFile("open") }, icon("folderOpen"), t("Open another…")),
        h("button", { class: "btn", onclick: () => changeDataFile("new") }, icon("plus"), t("New…")))),
    setRow(t("Move the data"), t("The data file and its folder move together; the window goes on with them in the new place"),
      h("button", { class: "btn", onclick: () => changeDataFile("move") }, icon("folder"), t("Move to another folder…"))),
    setRow(t("Export"), t("One zip with the data file, its folder and the exported PDFs"),
      h("button", { class: "btn", onclick: exportData }, icon("download"), t("Export all as a zip…"))),
  ];
}
