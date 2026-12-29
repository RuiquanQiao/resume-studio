// Chat sidebar: a session of the user's own coding agent (Claude Code, Codex, Qwen Code, Pi,
// DeepSeek Harness — picked per chat) with the parts of its own UI that matter here —
// agent / model / effort / permission-mode pickers, permission cards, the agent's questions and plan
// approval, slash commands and skills, attachments, a message queue, the task list,
// context use and plan limits, interrupt and fork.
// Loaded after ui.js and before app.js; it only defines functions (app.js's state is
// read when they run), so the load order stays: ui.js, chat.js, app.js.
"use strict";

// (i18n.js is loaded before this file, so t() works in these tables)
const TOOL_NAMES = {
  Read: t("Read"), Edit: t("Edit"), MultiEdit: t("Edit"), Write: t("Write"), NotebookEdit: t("Edit notebook"), Glob: t("Find files"), Grep: t("Search content"),
  Bash: t("Run command"), PowerShell: t("Run command"), Skill: t("Use skill"), WebFetch: t("Open web page"), WebSearch: t("Search the web"),
  TodoWrite: t("Plan"), TaskCreate: t("New task"), TaskUpdate: t("Update task"), TaskList: t("View tasks"), TaskGet: t("View tasks"),
  Task: t("Subtask"), Agent: t("Subtask"), AskUserQuestion: t("Ask you"), ExitPlanMode: t("Submit plan"), EnterPlanMode: t("Enter plan mode"),
  ToolSearch: t("Load tools"), Monitor: t("Monitor"), TaskOutput: t("Subtask output"), TaskStop: t("Stop subtask"),
};
const TOOL_ACTIONS = {
  Write: t("write a file"), Edit: t("edit a file"), MultiEdit: t("edit a file"), NotebookEdit: t("edit a notebook"), Bash: t("run a command"), PowerShell: t("run a command"),
  WebFetch: t("open a web page"), WebSearch: t("search the web"), Read: t("read a file"), Glob: t("find files"), Grep: t("search file contents"), Skill: t("use a skill"),
};
// a connected server's tool by words, not its internal id: mcp__mail__send_message -> "mail: send message"
const plainTool = (name) => String(name || "").replace(/^mcp__(.+?)__(.+)$/, (_, srv, tool) => `${srv}: ${tool}`.replace(/_/g, " "));
const toolName = (name) => TOOL_NAMES[name] || plainTool(name);
const toolAction = (tool) => TOOL_ACTIONS[tool] || t("use {tool}", { tool: plainTool(tool) });
const MODE_INFO = {
  default: { label: t("Ask every time"), short: t("Ask"), icon: "hand", desc: t("Asks you before editing files or running commands") },
  acceptEdits: { label: t("Accept edits"), short: t("Auto edit"), icon: "pen", desc: t("Edits files directly; still asks before risky commands") },
  plan: { label: t("Plan mode"), short: t("Plan"), icon: "plan", desc: t("Read-only; proposes a plan and acts once you approve") },
  auto: { label: t("Auto"), short: t("Auto"), icon: "bolt", desc: t("Claude Code's safety checks decide; asks only when something is risky") },
};
const MODE_CYCLE = ["default", "acceptEdits", "plan"];   // Shift+Tab, like the terminal
const EFFORT_INFO = {
  low: ["Low", t("Fastest, uses the least quota")], medium: ["Medium", t("Balance of speed and quality")], high: ["High", t("Thinks more carefully")],
  xhigh: ["XHigh", t("Very careful, slower")], max: ["Max", t("Deepest, uses the most quota")],
};
// [label, desc] of an effort level: "" is the agent's own choice; other agents add their own levels (Pi's "minimal")
function effortInfo(lv) {
  if (!lv) return [t("Auto"), t("{tool} decides per task", { tool: agentOf().name })];
  return EFFORT_INFO[lv] || [lv[0].toUpperCase() + lv.slice(1), ""];
}
// slash commands this window handles itself (the rest go to Claude Code as typed)
const LOCAL_COMMANDS = [
  { name: "model", desc: t("Switch model"), hint: t("[model]") },
  { name: "effort", desc: t("Set the effort level"), hint: "[low|medium|high|xhigh|max|auto]" },
  { name: "permissions", desc: t("Switch permission mode (or press Shift+Tab)"), hint: "" },
  { name: "clear", desc: t("Start a new chat"), hint: "" },
  { name: "rename", desc: t("Rename this chat"), hint: t("<name>") },
  { name: "login", desc: t("Sign in to the command line tool in a new terminal window"), hint: "" },
];
// Claude Code's most used built-ins, for languages other than English (the rest keep Claude Code's own description)
const BUILTIN_DESC = {
  compact: "Compact the context: clear the history, keep a summary", context: "Show context usage", usage: "Show this session's cost and plan usage", cost: "Show this session's cost",
  init: "Create a CLAUDE.md for this folder", memory: "Edit memory files", review: "Review code changes", "code-review": "Review code changes",
  "security-review": "Security review", agents: "Manage subagents", mcp: "Manage MCP servers", help: "Help", recap: "Recap this chat",
  insights: "Usage insights", "output-style": "Switch the reply style", autocompact: "Set up auto-compact", "update-config": "Change Claude Code settings",
};
const commandDesc = (c) => (I18N.lang !== "en" && BUILTIN_DESC[c.name] ? t(BUILTIN_DESC[c.name]) : c.desc);
// commands that only make sense in the terminal's full-screen UI
const TERMINAL_ONLY = new Set(["doctor", "color", "reload-plugins", "config", "theme", "logout", "terminal-setup",
  "vim", "exit", "quit", "ide", "keybindings", "statusline", "hooks", "install-github-app", "heapdump", "upgrade", "resume"]);

const askEls = new Map();   // ask id -> its card, reused while the reply streams so typed answers survive

// ---------------------------------------------------------------- helpers
function shortHint(hint) {
  if (!hint) return "";
  if (/^[a-zA-Z]:[\\/]|^\//.test(hint)) { const parts = hint.split(/[\\/]/); return parts.slice(-2).join("/"); }
  return hint;
}
function modelName(id) {
  if (!id) return "";
  let s = String(id);
  const oneM = s.endsWith("[1m]");
  s = s.replace(/\[1m\]$/, "");
  const m = s.match(/^(?:claude-)?([a-z]+)((?:-\d+)*)$/);
  if (!m) return String(id);
  let nums = m[2].split("-").filter(Boolean);
  if (nums.length && nums[nums.length - 1].length === 8) nums = nums.slice(0, -1);
  return m[1][0].toUpperCase() + m[1].slice(1) + (nums.length ? " " + nums.join(".") : "") + (oneM ? " · 1M" : "");
}
const fmtK = (n) => (n >= 1000 ? `${Math.round(n / 100) / 10}k`.replace(".0k", "k") : String(n));
// dates and times in the interface language's own format
const LOCALE = I18N.lang === "zh" ? "zh-CN" : I18N.lang;
function resetText(epoch) {
  if (!epoch) return "";
  const d = new Date(epoch * 1000), now = new Date();
  const hm = d.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return t("today {time}", { time: hm });
  if (d - now > 6 * 86400e3) return d.toLocaleDateString(LOCALE, { month: "short", day: "numeric" });   // a month-long window (Codex)
  return `${d.toLocaleDateString(LOCALE, { weekday: "short" })} ${hm}`;
}
function relTime(epoch) {
  const d = (Date.now() / 1000 - epoch) / 60;
  if (d < 1) return t("just now");
  const rtf = new Intl.RelativeTimeFormat(LOCALE, { numeric: "auto", style: "short" });
  if (d < 60) return rtf.format(-Math.floor(d), "minute");
  if (d < 60 * 24) return rtf.format(-Math.floor(d / 60), "hour");
  return dbvYmd(new Date(epoch * 1000));   // as every other plain date in the window: 2026-12-17
}
// a narrow window (half a screen, down to the window's 760px): the chat floats over the work instead of taking
// a column, opened and closed from the same Claude button; the docked choice (W.chat) is kept for a wide window
const NARROW = matchMedia("(max-width: 1099px)");
const chatFloats = () => NARROW.matches;
// the chat is on screen: the left pane, docked or floating
const chatShown = () => chatFloats() ? document.body.dataset.chatFloat === "open" : W.chat === "on";
const fileUrl = (path) => `/api/chats/${ui.chat.id}/file?path=${encodeURIComponent(path)}`;

// ---------------------------------------------------------------- the agent and what it offers
// Every agent the app knows, as the server last listed them (installed, signed in, how to get it).
// Until the server's list arrives, their names (core/agents.py) keep the first paint right.
const AGENT_NAMES = { claude: ["Claude Code", "Claude", "claude"], codex: ["Codex", "Codex", "codex"], qwen: ["Qwen Code", "Qwen", "qwen"],
  pi: ["Pi", "Pi", "pi"], dsh: ["DeepSeek Harness", "DeepSeek", "dsh"] };
const agentList = () => (ui.claude && ui.claude.agents) || Object.entries(AGENT_NAMES).map(([id, [name, short, exe]]) =>
  ({ id, name, short, exe, installed: true, fork: id === "claude" || id === "codex", protocol: { claude: "claude", codex: "codex", pi: "pi" }[id] || "acp" }));
// The open chat's agent; a new chat starts on the last one picked. Chats from before agents could be
// picked have none recorded and were all Claude Code's.
function chatAgentId() {
  const m = ui.chat.meta;
  if (m && m.agent) return m.agent;
  if (m && (m.session_id || m.fork || ui.chat.messages.length)) return "claude";
  return (ui.claude && ui.claude.defaults && ui.claude.defaults.agent) || "claude";
}
function agentOf(id = chatAgentId()) {
  return agentList().find((a) => a.id === id) || { id, name: id, short: id, exe: id, installed: true, fork: false, protocol: "" };
}
function agentIconName(id) {
  return ({ claude: "agentClaude", codex: "agentCodex", qwen: "agentQwen", pi: "agentPi", dsh: "agentDeepSeek" })[id] || "chat";
}
// Settings → AI assistant: every agent in sight, with what it still needs before it can be used
function agentSettingsField() {
  const box = h("section", { class: "set-group", id: "agent-settings" });
  const paint = () => keepFocus(box, () => box.replaceChildren(
    setText(t("Agent provider"), t("The agent used for new chats and this chat when it is empty")),
    radioGroup(t("Agent provider"), agentList().map((a) => ({ ...a, value: a.id })), pendingAgentSetting || chatAgentId(),
      (id) => { pendingAgentSetting = agentOf(id).installed ? id : undefined; if (!pendingAgentSetting) pickAgent(agentOf(id)); else { paint(); settingsSave(); } },
      (a) => {
        const lacks = !a.installed ? t("Not installed") : a.signed_in === false ? t("Not signed in") : "";
        const how = !a.installed ? t("Install: {cmd}", { cmd: "`" + a.install + "`" }) : a.signed_in === false ? a.login : "";   // with commands in backticks
        const mark = icon(agentIconName(a.id));
        mark.classList.add("agent-mark");
        return [h("span", { class: "set-dot" }), mark, h("span", { class: "set-text" }, h("span", { class: "set-label" }, a.name), how ? h("span", { class: "hint", html: mdInline(how) }) : a.account && h("span", { class: "hint" }, a.account)),
          lacks && h("span", { class: "chip warn" }, lacks)];
      }, "set-list")));
  paint();
  return box;
}
// whether a button that asks the AI starts a new chat (aiNewChat)
let pendingAiNewChat;
function aiNewChatField() {
  const box = h("div", { class: "set-lines", id: "ai-new-chat" });
  const paint = () => keepFocus(box, () => {
    const on = pendingAiNewChat ?? aiNewChat();
    box.replaceChildren(setSwitch(on, () => { pendingAiNewChat = !on; paint(); settingsSave(); }, t("Buttons that ask the AI start a new chat"),
      t("A new chat starts small, so each button uses less of your plan than going on in a long chat. Off: buttons go on in the chat that is open")));
  });
  paint();
  return box;
}
async function applyAiNewChat() {
  if (pendingAiNewChat === undefined) return;
  const v = pendingAiNewChat;
  if (v !== aiNewChat()) {
    const r = await api("PUT", "/api/prefs", { ai_new_chat: v });
    if (S && S.claude) S.claude.ai_new_chat = r.ai_new_chat;
  }
  if (pendingAiNewChat === v) pendingAiNewChat = undefined;   // flipped again meanwhile: that one is still to go
}
let pendingAgentSetting;
async function applyAgentSetting() {
  const id = pendingAgentSetting;
  if (!id) return;
  await pickAgent(agentOf(id));
  if (pendingAgentSetting === id) pendingAgentSetting = undefined;
}
function agentShortOf(chatId) {
  const c = ui.chat.list.find((x) => x.id === chatId);
  return agentOf(!c ? chatAgentId() : c.agent || (c.session_id ? "claude" : chatSettings().agent)).short;
}

async function loadClaudeInfo(refresh = false, agent = chatAgentId()) {
  try {
    const r = await api("GET", `/api/claude?agent=${encodeURIComponent(agent)}` + (refresh ? "&refresh=1" : ""));
    const first = !(ui.claude && ui.claude.agents);
    ui.agentInfo = { ...ui.agentInfo, [r.agent]: r };
    if (r.agent === chatAgentId() || !ui.claude) { ui.claude = { ...ui.claude, ...r }; ui.chat.available = r.available; }
    else ui.claude = { ...ui.claude, agents: r.agents, defaults: r.defaults };
    if (!r.defaults) {                                        // carry over a choice the page used to keep itself
      const old = localDefaults();
      if (old) ui.claude.defaults = (await api("PUT", "/api/chat-defaults", old)).defaults;
    }
    if (first) renderChat();   // the welcome and the sign-in help name the agent as it is installed
    // the first call goes out before the remembered agent is known: its answer names it, so read that one's too
    if (r.agent === agent && chatAgentId() !== agent) { syncAgent(); return; }
  } catch (_) { /* keep what we had */ }
  renderPickers();
}
// the open chat runs on another agent than the info shown: show that agent's (cached at once, then fresh)
function syncAgent() {
  const id = chatAgentId();
  if (ui.claude && ui.claude.agent === id) return;
  const cached = ui.agentInfo && ui.agentInfo[id];
  if (cached) ui.claude = { ...ui.claude, ...cached, agents: (ui.claude || {}).agents || cached.agents, defaults: (ui.claude || {}).defaults };
  loadClaudeInfo(false, id);
}

const info = () => (ui.claude && ui.claude.agent === chatAgentId() && ui.claude.info) || null;
// what the next message will use: the open chat's choice, or the remembered one for a new chat
function chatSettings() {
  if (ui.chat.meta) return { model: ui.chat.meta.model_choice || null, effort: ui.chat.meta.effort || null, mode: ui.chat.meta.mode || null, agent: chatAgentId() };
  const d = { model: null, effort: null, mode: null, ...((ui.claude && ui.claude.defaults) || localDefaults() || {}) };
  return { ...d, agent: d.agent || "claude" };
}
function localDefaults() { try { return JSON.parse(store("chat-defaults") || "null"); } catch (_) { return null; } }
// new chats start with the last choice, like Claude Code; the app's prefs keep it, so a new port or restart doesn't lose it
// false: refused (an unknown model), and the choice before it stays: kept, it made every new chat fail
async function saveDefaults(next) {
  const was = ui.claude && ui.claude.defaults;
  ui.claude = { ...ui.claude, defaults: next };
  try { ui.claude.defaults = (await api("PUT", "/api/chat-defaults", next)).defaults; store("chat-defaults", null); }
  catch (e) {
    if (!e.status || e.status >= 500) return true;   // the server is away: kept for this session
    ui.claude.defaults = was;
    toast(e.message);
    return false;
  }
  return true;
}
function allModels() { const i = info(); return i ? [...i.models, ...i.more_models] : []; }
function modelEntry(value) { return allModels().find((m) => m.value === value) || null; }
// {name, efforts, auto, tag} of the model the next message will use
function effectiveModel() {
  const { model } = chatSettings();
  const i = info();
  if (model) {
    const m = modelEntry(model);
    return m ? { name: m.name, efforts: m.efforts, auto: m.auto_mode, tag: m.tag } : { name: modelName(model), efforts: i ? i.efforts : [], auto: true };
  }
  const actual = ui.chat.meta && ui.chat.meta.model;
  const resolved = actual || (i && i.default_model.resolved) || "";
  const m = allModels().find((x) => x.resolved === resolved || x.value === resolved);
  const name = agentOf().protocol === "claude" ? modelName(resolved) : (m && m.name) || resolved;
  return { name: name || (i ? t(i.default_model.name) : t("Default model")), efforts: m ? m.efforts : i ? i.efforts : [], auto: m ? m.auto_mode : true, follows: true };
}
function effectiveMode() {
  const { mode } = chatSettings();
  if (mode) return mode;
  return (ui.chat.meta && ui.chat.meta.mode_actual) || (info() && info().permission_mode) || "default";
}
// the permission modes the agent has, each {id, label, short, icon, desc}: Claude Code's and Codex's are
// the same four (Codex's described in its own terms by the server); an ACP agent names its own
function modeList() {
  const raw = (ui.claude && ui.claude.agent === chatAgentId() && ui.claude.modes) || (agentOf().protocol === "claude" ? Object.keys(MODE_INFO) : []);
  return raw.map((m) => {
    const id = typeof m === "string" ? m : m.id, base = MODE_INFO[id];
    if (typeof m === "string") return base ? { id, ...base } : null;
    return { id, label: m.label || (base && base.label) || id, short: m.label || (base && base.short) || id, icon: base ? base.icon : "shield", desc: m.desc || (base && base.desc) || "" };
  }).filter(Boolean);
}
const modeInfo = (id) => modeList().find((m) => m.id === id) || (MODE_INFO[id] ? { id, ...MODE_INFO[id] } : { id, label: id, short: id, icon: "shield", desc: "" });

async function setChatSetting(field, value) {
  const next = { ...chatSettings(), [field]: value };
  if (field === "model" && value) {                           // an effort the new model can't do falls back to auto
    const m = modelEntry(value);
    if (m && next.effort && !m.efforts.includes(next.effort)) { next.effort = null; if (ui.chat.id) await setChatSetting("effort", null); }
  }
  if (!(await saveDefaults({ model: next.model, effort: next.effort, mode: next.mode, agent: chatAgentId() }))) { renderPickers(); return; }
  if (ui.chat.id) {
    try {
      ui.chat.meta = await api("PUT", "/api/chats/" + ui.chat.id, { [field]: value });
      const i = ui.chat.list.findIndex((c) => c.id === ui.chat.id);
      if (i >= 0) ui.chat.list[i] = ui.chat.meta;
      if (ui.chat.running && field === "effort") toast(t("The effort level applies from the next message"));
    } catch (e) { toast(e.message); }
  }
  renderPickers();
}

// ---------------------------------------------------------------- pickers (composer bar)
function renderPickers() {
  const em = effectiveModel(), mode = effectiveMode(), s = chatSettings(), ag = agentOf();
  const mb = $("#chat-model-btn"), ab = $("#chat-agent-btn"), pb = $("#chat-mode-btn");
  if (!mb) return;
  // the agent that answers: its mark, with a dot while it can't be used yet
  const lacks = !ag.installed || ag.signed_in === false;
  ab.replaceChildren(icon(agentIconName(ag.id)), lacks ? h("span", { class: "ag-dot" }) : "", icon("chev"));
  setTip(ab, !ag.installed ? t("{name} isn't installed · click to pick another agent", { name: ag.name })
    : ag.signed_in === false ? t("{name} isn't signed in · click to pick another agent", { name: ag.name }) : t("Agent: {name} · click to switch", { name: ag.name }));
  // the model, and its effort level once one has been picked (left to the agent, it says nothing here)
  mb.replaceChildren(h("span", { class: "lbl" }, em.name), s.effort && em.efforts.length ? h("span", { class: "eff" }, effortInfo(s.effort)[0]) : "", icon("chev"));
  setTip(mb, [em.follows ? t("Model: {name} (following {tool}'s setting)", { name: em.name, tool: ag.name }) : t("Model: {name}", { name: em.name }),
    em.efforts.length && t("Effort: {level}", { level: effortInfo(s.effort)[0] })].filter(Boolean).join(" · "));
  const modes = modeList();
  if (!modes.length) {
    pb.replaceChildren(icon("shield"), h("span", { class: "lbl" }, "—"));
    pb.disabled = true;
    delete pb.dataset.mode;
    setTip(pb, ag.protocol === "pi" ? t("{name} doesn't ask before acting, so it has no permission modes", { name: ag.name })
      : t("{name} lists its permission modes once a chat has started", { name: ag.name }));
  } else {
    const mi = modeInfo(mode);
    pb.disabled = false;
    pb.replaceChildren(icon(mi.icon), h("span", { class: "lbl" }, mi.short));
    pb.dataset.mode = mode;
    pb.classList.toggle("named", /bypass|full|yolo/i.test(mode));   // acting without asking is said in words, not by a sign alone
    setTip(pb, `${s.mode ? t("Permission mode: {mode}", { mode: mi.label }) : t("Permission mode: {mode} (following {tool}'s setting)", { mode: mi.label, tool: ag.name })} · ${t("Shift+Tab to switch")}`);
  }
  $("#chat-input").placeholder = t("Ask {agent}, or type / for commands", { agent: ag.short });
  setTip($("#chat-stop"), `${t("Stop ({agent} stops after the current step)", { agent: ag.short })}${chatFloats() ? "" : " · Esc"}`);
  if (typeof paintChatToggle === "function") paintChatToggle();
  renderContextRing();
  fitBar();
}
// The bar is one line at every width and in every language: what matters least goes first, and stays in the tip.
const BAR_STEPS = ["no-arrows", "no-effort", "no-mode-name", "tight"];
function fitBar() {
  const bar = $("#composer-bar");
  if (!bar || !bar.clientWidth) return;
  bar.classList.remove(...BAR_STEPS);
  for (const step of BAR_STEPS) {
    if (bar.scrollWidth <= bar.clientWidth) return;
    bar.classList.add(step);
  }
}

// ---------------------------------------------------------------- the agent picker
// Every agent the user may have, as their own command line tool with its own sign-in. A chat stays on the agent it
// started on (its history lives there), so picking another for a chat that has begun opens a new chat.
function openAgentMenu(anchor = $("#chat-agent-btn")) {
  const cur = chatAgentId();
  const panel = h("div", { class: "picker", role: "menu", "aria-label": t("Agent") }, h("div", { class: "pk-head" }, t("Agent")));
  agentList().forEach((a, n) => {
    const tag = !a.installed ? t("Not installed") : a.signed_in === false ? t("Not signed in") : null;
    const plain = (s) => String(s || "").replace(/`/g, "");
    const desc = !a.installed ? t("Install: {cmd}", { cmd: a.install }) : a.signed_in === false ? plain(a.login) : a.account || "";
    const item = pickerItem({ label: a.name, desc, tag, on: a.id === cur, hint: String(n + 1), cls: a.installed ? "" : "off", onClick: () => pickAgent(a) });
    item.dataset.num = String(n + 1);
    item.prepend(h("span", { class: "pk-icon bare" }, icon(agentIconName(a.id))));
    panel.append(item);
  });
  const begun = ui.chat.id && (ui.chat.messages.length || ui.chat.running);
  panel.append(h("div", { class: "menu-sep" }), h("div", { class: "pk-note" }, begun
    ? t("This chat stays with {name}; picking another agent opens a new chat.", { name: agentOf(cur).name })
    : t("Each agent signs in with its own command line tool; nothing is shared between them.")),
  h("button", { type: "button", class: "pk-more", onclick: () => { closeFloat(); openSettings("ai"); } }, h("span", null, t("AI assistant settings")), icon("chevRight")));
  openPicker(anchor, panel);
}

function pickerItem({ label, desc, tag, on, hint, disabled, onClick, cls = "" }) {
  return h("button", { type: "button", role: "menuitemradio", class: "pk-item " + cls, "aria-checked": String(!!on), disabled,
    onclick: () => { closeFloat(); onClick(); } },
    h("span", { class: "pk-main" }, h("span", { class: "pk-label" }, label, tag && h("span", { class: "pk-tag" }, tag)), desc && h("span", { class: "pk-desc" }, desc)),
    h("span", { class: "pk-side" }, on ? icon("check") : hint ? h("span", { class: "pk-num" }, hint) : null));
}
function pickerKeys(panel) {
  panel.addEventListener("keydown", (e) => {
    if (/^[1-9]$/.test(e.key)) {
      const hit = panel.querySelector(`.pk-item[data-num="${e.key}"]:not(:disabled)`);
      if (hit) { e.preventDefault(); hit.click(); }
      return;
    }
    const chip = e.target.closest(".pk-step"), side = { ArrowLeft: -1, ArrowRight: 1 }[e.key];   // the effort levels sit side by side
    if (chip && side) {
      const all = [...panel.querySelectorAll(".pk-step")];
      e.preventDefault();
      all[(all.indexOf(chip) + side + all.length) % all.length].focus();
      return;
    }
    menuKeys(e, panel, ".pk-item:not(:disabled), .pk-more, .pk-custom input, .pk-custom button, .pk-step, .pk-reset, .pk-back, .pk-go");
  });
}
function openPicker(anchor, panel) {
  pickerKeys(panel);
  openFloat(anchor, panel, { place: "top", align: "end" });
  // the next key press must land in the panel: the chosen item if it is visible (not inside a collapsed "More models")
  const visible = [...panel.querySelectorAll(".pk-item:not(:disabled)")].filter((b) => b.offsetParent);
  (visible.find((b) => b.getAttribute("aria-checked") === "true") || visible[0] || panel).focus({ preventScroll: true });
}

const validModelId = (v) => /^[A-Za-z0-9][A-Za-z0-9._:/\-[\]]{0,120}$/.test(v);
// the model and its effort level in one menu: they are one choice, how strong an answer to ask for (`at`: "effort", /effort)
function openModelMenu(anchor = $("#chat-model-btn"), at = "") {
  const i = info(), s = chatSettings();
  if (!i) { toast(ui.claude && ui.claude.error ? ui.claude.error : t("Reading {tool}'s model list…", { tool: agentOf().name })); loadClaudeInfo(true); return; }
  const em = effectiveModel();
  const panel = h("div", { class: "picker", role: "menu", "aria-label": t("Model") }, h("div", { class: "pk-head" }, t("Model")));
  i.models.forEach((m, n) => {
    const on = s.model ? s.model === m.value : em.follows && m.resolved === (ui.chat.meta && ui.chat.meta.model || i.default_model.resolved);
    const item = pickerItem({ label: m.name, tag: m.tag && t(m.tag), on, hint: String(n + 1), onClick: () => setChatSetting("model", m.value) });
    if (m.desc) setTip(item, t(m.desc));
    item.dataset.num = String(n + 1);
    panel.append(item);
  });
  const more = h("div", { class: "pk-more-body hidden" });
  const moreBtn = h("button", { type: "button", class: "pk-more", "aria-expanded": "false",
    onclick: () => { const open = more.classList.toggle("hidden") === false; moreBtn.setAttribute("aria-expanded", String(open)); placeFloat(Float.cur); } },
    h("span", null, t("More models")), icon("chevRight"));
  more.append(pickerItem({ label: t("Follow {tool}'s setting", { tool: agentOf().name }), desc: i.default_model.name ? t("currently {name}", { name: t(i.default_model.name) }) : "",
    on: !s.model, onClick: () => setChatSetting("model", null) }));
  for (const m of i.more_models) {
    const item = pickerItem({ label: m.name, tag: m.tag && t(m.tag), on: s.model === m.value, onClick: () => setChatSetting("model", m.value) });
    if (m.desc) setTip(item, t(m.desc));
    more.append(item);
  }
  const example = { claude: "claude-opus-4-1", codex: "gpt-5.6-terra", pi: "anthropic/claude-sonnet-4-5" }[agentOf().protocol] || "model-id";
  const custom = h("input", { placeholder: t("Model ID, e.g. {id}", { id: example }), spellcheck: "false", "aria-label": t("Model ID"),
    value: s.model && !modelEntry(s.model) ? s.model : "" });
  const useCustom = () => {
    const v = custom.value.trim();
    if (!validModelId(v)) { custom.classList.add("bad"); return; }
    closeFloat(); setChatSetting("model", v);
  };
  custom.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); useCustom(); } e.stopPropagation(); });
  custom.addEventListener("input", () => custom.classList.remove("bad"));
  more.append(h("div", { class: "pk-custom" }, custom, h("button", { type: "button", class: "btn sm", onclick: useCustom }, t("Use"))));
  if (s.model && !i.models.some((m) => m.value === s.model)) { more.classList.remove("hidden"); moreBtn.setAttribute("aria-expanded", "true"); }
  panel.append(moreBtn, more, h("div", { class: "menu-sep" }), ...effortPart(em, s.effort || ""));
  // how it may act belongs to the same choice (user, 2026-12-29); the bar keeps its shield, so what it may do now is
  // always in sight
  if (modeList().length) {
    const mi = modeInfo(effectiveMode());
    panel.append(h("div", { class: "menu-sep" }), h("button", { type: "button", class: "pk-go", role: "menuitem", "aria-haspopup": "menu", onclick: () => openModeMenu(anchor, () => openModelMenu(anchor)) },
      h("span", null, t("Permission mode")), h("span", { class: "pk-value" }, mi.short), icon("chevRight")));
  }
  openPicker(anchor, panel);
  const chip = at === "effort" && (panel.querySelector('.pk-step[aria-checked="true"]') || panel.querySelector(".pk-step"));
  if (chip) chip.focus();
}
// the levels as steps on one line, from quick to thorough; the one in hand is named beside the heading, and what it
// means is said below it while one is pointed at
function effortPart(em, cur) {
  if (!em.efforts.length) return [h("div", { class: "pk-head" }, t("Effort")), h("div", { class: "pk-note" }, t("{name} has no effort levels", { name: em.name }))];
  const at = em.efforts.indexOf(cur);
  // every level's name lies in the one place, only the current one seen: pointing along the scale moves nothing
  const names = em.efforts.map((lv) => h("span", { "data-level": lv }, effortInfo(lv)[0]));
  const steps = em.efforts.map((lv, n) => {
    const b = h("button", { type: "button", role: "menuitemradio", class: "pk-step" + (n <= at ? " in" : ""), "aria-checked": String(cur === lv), "aria-label": effortInfo(lv)[0], "data-level": lv,
      onpointerenter: () => say(lv), onfocus: () => say(lv), onclick: () => { closeFloat(); setChatSetting("effort", lv); } }, h("i"));
    setTip(b, effortInfo(lv)[1] || "");
    return b;
  });
  const say = (lv) => { const n = em.efforts.indexOf(lv); names.forEach((x, k) => x.classList.toggle("on", k === n)); steps.forEach((b, k) => b.classList.toggle("in", k <= n)); };
  const reset = cur && h("button", { type: "button", class: "pk-reset", title: t("Use default"), "aria-label": t("Use default"), onclick: () => { closeFloat(); setChatSetting("effort", null); } }, icon("undo"));
  const line = h("div", { class: "pk-steps", role: "group", "aria-label": t("Effort"), onpointerleave: () => say(cur) }, steps);
  say(cur);
  return [h("div", { class: "pk-line pk-effort" }, h("span", null, t("Effort")), h("span", { class: "pk-value pk-names" }, names), reset || "", line)];
}
function openEffortMenu() {
  const em = effectiveModel();
  if (!em.efforts.length) { toast(t("{name} has no effort levels", { name: em.name })); return; }
  openModelMenu(undefined, "effort");
}

function openModeMenu(anchor = $("#chat-mode-btn"), back = null) {
  const s = chatSettings(), em = effectiveModel(), modes = modeList();
  if (!modes.length) return;
  const base = (ui.chat.meta && !ui.chat.meta.mode && ui.chat.meta.mode_actual) || (info() && info().permission_mode) || "default";
  const panel = h("div", { class: "picker told", role: "menu", "aria-label": t("Permission mode") }, h("div", { class: "pk-head" },
    back && h("button", { type: "button", class: "pk-back", "aria-label": t("Back"), onclick: back }, icon("chevLeft")), t("Permission mode"), h("span", { class: "pk-head-hint" }, t("Shift+Tab to switch"))));
  modes.forEach((mi, n) => {
    const noAuto = mi.id === "auto" && agentOf().protocol === "claude" && !em.auto;
    const item = pickerItem({ label: mi.label, desc: noAuto ? t("{name} has no auto mode", { name: em.name }) : mi.desc, on: s.mode === mi.id,
      hint: String(n + 1), disabled: noAuto, onClick: () => setChatSetting("mode", mi.id) });
    item.dataset.num = String(n + 1);
    item.prepend(h("span", { class: "pk-icon" }, icon(mi.icon)));
    panel.append(item);
  });
  panel.append(h("div", { class: "menu-sep" }), pickerItem({ label: t("Follow {tool}'s setting", { tool: agentOf().name }), desc: t("currently “{mode}”", { mode: modeInfo(base).label }), on: !s.mode, onClick: () => setChatSetting("mode", null) }));
  openPicker(anchor, panel);
}

function cycleMode() {
  const ids = modeList().map((m) => m.id);
  const cycle = agentOf().protocol === "claude" ? MODE_CYCLE : ids.filter((id) => id !== "auto");
  if (!cycle.length) return;
  const next = cycle[(cycle.indexOf(effectiveMode()) + 1) % cycle.length];
  setChatSetting("mode", next);
  toast(t("Permission mode: {mode}", { mode: modeInfo(next).label }), { ms: 1400 });
}

async function pickAgent(a) {
  if (!a.installed) {
    try { await navigator.clipboard.writeText(a.install); } catch (_) { /* the toast still says it */ }
    toast(t("{name} isn't installed. Run {cmd} in a terminal (copied), sign in, then pick it again.", { name: a.name, cmd: a.install }), { ms: 9000 });
    return;
  }
  if (a.id === chatAgentId()) return;
  // another agent's model and mode mean nothing here: this agent's own last picks come back instead
  const own = { model: null, effort: null, mode: null, ...((((ui.claude || {}).defaults || {}).by_agent || {})[a.id]), agent: a.id };
  if (!(await saveDefaults(own))) return;
  const begun = ui.chat.id && (ui.chat.messages.length || ui.chat.running || (ui.chat.meta || {}).session_id);
  if (begun) {
    if (!(await newChat(own))) return;
    toast(t("A new chat with {name}", { name: a.name }), { ms: 2400 });
  } else if (ui.chat.id) {
    try {
      ui.chat.meta = await api("PUT", "/api/chats/" + ui.chat.id, { agent: a.id });
      const restore = { model: own.model, effort: own.effort, mode: own.mode };   // the server cleared the old agent's
      if (own.model || own.effort || own.mode) ui.chat.meta = await api("PUT", "/api/chats/" + ui.chat.id, restore);
      const i = ui.chat.list.findIndex((c) => c.id === ui.chat.id);
      if (i >= 0) ui.chat.list[i] = ui.chat.meta;
    } catch (e) { toast(e.message); return; }
  }
  await loadClaudeInfo(false, a.id);
  renderChat();
  renderComposerState();
  renderChatSelect();
}

// ---------------------------------------------------------------- context ring + limits
// {c, p, known}: known only when both numbers are real; right after /compact the new size is not reported yet
function contextUse() {
  const c = ui.chat.meta && ui.chat.meta.context;
  const known = !!(c && c.window > 0 && Number.isFinite(c.used));
  return { c, known, p: known ? Math.min(1, c.used / c.window) : 0 };
}

function renderContextRing() {
  const btn = $("#chat-ctx-btn");
  if (!btn) return;
  const { c, p, known } = contextUse();
  const r = 6.5, len = 2 * Math.PI * r;
  btn.innerHTML = `<svg viewBox="0 0 18 18" class="ring" aria-hidden="true"><circle cx="9" cy="9" r="${r}" class="bg"/>` +
    `<circle cx="9" cy="9" r="${r}" class="fg" stroke-dasharray="${(len * p).toFixed(2)} ${len.toFixed(2)}" transform="rotate(-90 9 9)"/></svg>` + (known ? `<span class="lbl">${Math.round(p * 100)}%</span>` : "");
  btn.classList.toggle("warn", p >= 0.7);
  btn.classList.toggle("bad", p >= 0.9);
  setTip(btn, known ? t("Context used: {used} / {window} ({pct}%) · click for plan usage", { used: fmtK(c.used), window: fmtK(c.window), pct: Math.round(p * 100) })
    : c && c.compacted ? t("Context compacted · usage updates after the next reply") : t("Context and usage"));
}

// The parts Claude Code counts the context in, each with its colour for good (never by size, or the colours would
// trade places from one reply to the next); a part it adds later comes under its own name, in grey
const CX_PARTS = [["Messages", () => t("Messages")], ["System tools", () => t("System tools")], ["Memory files", () => t("Memory files")],
  ["System prompt", () => t("System prompt")], ["Skills", () => t("Skills")], ["MCP tools", () => t("MCP tools")], ["Custom agents", () => t("Custom agents")]];
// smaller parts: named in the interface's language, in grey (seven colours are as many as can be told apart)
const CX_MORE = { "MCP server instructions": () => t("MCP server instructions") };
function contextParts(c) {
  const at = (x) => { const i = CX_PARTS.findIndex(([n]) => n === x.name); return i < 0 ? CX_PARTS.length : i; };
  const named = (x) => (at(x) < CX_PARTS.length ? { ...x, label: CX_PARTS[at(x)][1](), slot: at(x) + 1 } : { ...x, label: CX_MORE[x.name] ? CX_MORE[x.name]() : x.name, slot: 0 });
  const all = (c.parts || []).filter((x) => x.tokens > 0);
  const used = all.filter((x) => x.kind === "used").map(named).sort((a, b) => at(a) - at(b));
  const sum = (kind) => all.filter((x) => x.kind === kind).reduce((n, x) => n + x.tokens, 0);
  return { used, free: sum("free"), later: sum("deferred"),
    held: all.filter((x) => !["used", "free", "deferred"].includes(x.kind)).reduce((n, x) => n + x.tokens, 0) };   // kept back for compacting
}
const cxPct = (n, of) => { const p = (100 * n) / of; return p >= 10 ? Math.round(p) + "%" : p >= 0.1 ? p.toFixed(1) + "%" : "<0.1%"; };
function contextDetail(c) {
  const { used, free, later, held } = contextParts(c);
  const seg = (x) => h("i", { class: "cx-seg", "data-slot": x.slot, style: `flex-grow:${x.tokens}` });
  const line = (slot, label, n, tip) => {
    const el = h("div", { class: "cx-part", "data-slot": slot }, h("i", { class: "cx-dot" }), h("span", { class: "cx-name" }, label),
      h("span", { class: "cx-n" }, fmtK(n)), h("span", { class: "cx-p" }, slot === "later" ? "" : cxPct(n, c.window)));
    if (tip) setTip(el, tip);
    return el;
  };
  const files = (c.memory || []).map((f) => `${f.path} · ${fmtK(f.tokens)}`).join("\n");
  return [
    h("div", { class: "cx-segs", role: "img", "aria-label": used.map((x) => `${x.label} ${cxPct(x.tokens, c.window)}`).join(", ") },
      used.map(seg), held ? seg({ slot: "held", tokens: held }) : null, h("i", { class: "cx-seg", "data-slot": "free", style: `flex-grow:${Math.max(0, free)}` })),
    h("div", { class: "cx-parts" }, used.map((x) => line(x.slot, x.label, x.tokens, x.name === "Memory files" ? files : "")),
      held ? line("held", t("Reserved for compacting"), held) : null, free ? line("free", t("Free space"), free) : null,
      later ? line("later", t("Tools loaded on demand"), later, t("Not counted: a tool's description is loaded only when it is used")) : null),
  ];
}
// counted by Claude Code itself, outside the conversation: no message is sent and nothing is added to the chat.
// Every reply leaves it with the chat; it is asked for here only when the chat has none, or its model has changed since
function contextStale() {
  const m = ui.chat.meta, c = m && m.context;
  return !!(ui.chat.id && m && agentOf().protocol === "claude" && (!c || !c.parts || (c.for ?? null) !== (m.model_choice ?? null)));
}
const CX = { asking: "", failed: "" };
async function askContext(repaint) {
  const id = ui.chat.id;
  if (CX.asking === id) return;
  CX.asking = id; CX.failed = "";
  try {
    const r = await api("GET", `/api/chats/${id}/context`);
    if (r.context && ui.chat.id === id && ui.chat.meta) ui.chat.meta.context = r.context;
    if (!r.context || !r.context.parts) CX.failed = id;
  } catch { CX.failed = id; }
  CX.asking = "";
  if (ui.chat.id === id) { renderContextRing(); repaint(); }
}
function openContextPanel(anchor = $("#chat-ctx-btn")) {
  const panel = h("div", { class: "cx-pop", role: "dialog", "aria-label": t("Context and usage") });
  const paint = () => { panel.replaceChildren(...contextCard().filter(Boolean)); if (Float.cur && Float.cur.panel === panel) placeFloat(Float.cur); };
  const stale = contextStale();
  if (stale) CX.asking = "";
  if (stale) askContext(paint);
  paint();
  openFloat(anchor, panel, { place: "top", align: "end", focus: panel.querySelector("button:not(:disabled)"), onClose: () => { CX.paint = null; } });
  CX.paint = paint;   // a reply that ends while it is open is counted anew (chat.context)
}
function contextCard() {
  const { c, p, known } = contextUse();
  const lim = (ui.claude && ui.claude.limits) || {};
  const acct = info() && info().account;
  const level = (p) => (p >= 0.9 ? "bad" : p >= 0.7 ? "warn" : "");
  const bar = (p) => h("div", { class: "cx-bar " + level(p) }, h("i", { style: `width:${Math.round(Math.min(1, p) * 100)}%` }));
  // a line each: its name, how much is used, and under them the bar with when it starts anew
  const row = (name, val, p, note) => h("div", { class: "cx-row" }, h("div", { class: "cx-line" }, h("span", null, name), h("span", { class: "cx-val" }, val)),
    bar(p), note && h("div", { class: "cx-sub" }, note));
  const win = (key, label) => {
    const w = (lim.windows || {})[key];
    return w ? row(label, `${Math.round(w.utilization * 100)}%`, w.utilization, w.resetsAt && t("resets {when}", { when: resetText(w.resetsAt) })) : null;
  };
  // other agents' windows (Codex's 30-day one on a free plan) by their length
  const otherWins = Object.entries(lim.windows || {}).filter(([k, w]) => !["five_hour", "seven_day"].includes(k) && w && w.minutes)
    .map(([k, w]) => win(k, w.minutes >= 1440 ? t("Last {n} day", { n: Math.round(w.minutes / 1440) }, "Last {n} days") : t("Last {n} hour", { n: Math.round(w.minutes / 60) }, "Last {n} hours")));
  const isClaude = agentOf().protocol === "claude";
  const hasWins = Object.keys(lim.windows || {}).length > 0;   // a boolean: `{}`'s count 0 must not render as "0"
  const canAsk = !!(ui.chat.id && ui.chat.meta && ui.chat.meta.session_id && !ui.chat.meta.archived);
  const compact = isClaude && h("button", { type: "button", class: "btn icon sm ghost cx-compact", disabled: !canAsk, "aria-label": t("Compact context"),
    title: t("Compact context: the conversation so far is replaced by a summary"), onclick: () => { closeFloat(); sendChat("/compact"); } }, icon("compress"));
  const asking = CX.asking && CX.asking === ui.chat.id;
  const note = known && p >= 0.7 ? t("Nearly full: compacting frees room, and {agent} keeps the key points", { agent: agentOf().short })
    : asking && !(c && c.parts) ? t("Reading the breakdown…")
      : !known && c && c.compacted ? t("Compacted") + " · " + t("Usage updates after the next reply.")
        : !known && !asking ? t("Send a message to see how much context this chat uses.")
          : CX.failed && CX.failed === ui.chat.id ? t("The breakdown can't be read right now") : "";
  return [
    h("div", { class: "cx-row cx-ctx" },
      h("div", { class: "cx-line" }, h("span", { class: "cx-title" }, t("Context")),
        h("span", { class: "cx-val" }, known ? `${fmtK(c.used)} / ${fmtK(c.window)} (${Math.round(p * 100)}%)` : c && c.window > 0 ? t("window {size}", { size: fmtK(c.window) }) : ""), compact),
      ...(known && c.parts ? contextDetail(c) : [bar(p)]),
      note && h("div", { class: "cx-sub" }, note)),
    hasWins || acct && acct.plan ? h("div", { class: "menu-sep" }) : null,
    hasWins || acct && acct.plan ? h("div", { class: "pk-head" }, t("Plan usage"), acct && acct.plan && h("span", { class: "pk-tag" }, acct.plan)) : null,
    win("five_hour", t("Last 5 hours")), win("seven_day", t("This week")), ...otherWins,
    hasWins || !["claude", "codex"].includes(agentOf().protocol) ? null : h("div", { class: "cx-sub cx-none" }, t("Plan usage shows after the first reply.")),
    acct && acct.email ? h("div", { class: "cx-foot" }, acct.email) : null];
}

// ---------------------------------------------------------------- drafts
// What is typed and attached but not sent belongs to its chat: another chat opened has its own, and a reload keeps it.
const NO_CHAT = "new";      // typed before there is a chat
const drafts = new Map();   // chat id -> {text, files}
function draftOf(id) {
  if (!drafts.has(id)) {
    let files = [];
    try { files = JSON.parse(store("draft-files:" + id) || "[]"); } catch (_) { /* none */ }
    drafts.set(id, { text: store("draft:" + id) || "", files: files.map((f) => ({ ...f, preview: /^data:image\//.test(f.data || "") ? f.data : null })) });
  }
  return drafts.get(id);
}
function keepText() {
  const id = ui.chat.id || NO_CHAT, text = $("#chat-input").value;
  drafts.set(id, { ...draftOf(id), text });
  store("draft:" + id, text || null);
  paintSend();
}
function keepFiles() {
  const id = ui.chat.id || NO_CHAT, files = ui.chat.files;
  drafts.set(id, { ...draftOf(id), files });
  const bare = files.map(({ name, path, data }) => ({ name, path, data }));
  // a pasted file is its bytes: kept over a reload while they fit the browser's small store
  const size = bare.reduce((n, f) => n + (f.data || "").length, 0);
  store("draft-files:" + id, files.length ? JSON.stringify(size < 1.5e6 ? bare : bare.filter((f) => !f.data)) : null);
}
// the box as it should read now; the caret keeps its distance from the end
function fillBox(text, files) {
  const ta = $("#chat-input"), back = ta.value.length - ta.selectionEnd;
  if (ta.value !== text) { ta.value = text; ta.setSelectionRange(Math.max(0, text.length - back), Math.max(0, text.length - back)); }
  ui.chat.files = files;
  keepText();
  renderPendingFiles();
}
const bothTexts = (a, b) => (a.trim() && b.trim() ? a.trimEnd() + "\n\n" + b : a.trim() ? a : b);
// every change of the open chat goes through here: the box follows it
function setChatId(id) {
  const was = ui.chat.id || null;
  if (was === (id || null)) return;
  const box = { text: $("#chat-input").value, files: ui.chat.files };
  if (!was) fillBox("", []);   // typed before any chat was open: it goes along to the one that opens
  else { keepText(); keepFiles(); }
  ui.chat.id = id || null;
  const d = draftOf(id || NO_CHAT);
  fillBox(was ? d.text : bothTexts(d.text, box.text), was ? d.files : [...d.files, ...box.files]);
}
// a message that did not go comes back to the box of its chat, before anything typed since
function putBack(id, text, files = []) {
  if ((id || null) === (ui.chat.id || null)) { fillBox(bothTexts(text, $("#chat-input").value), [...files, ...ui.chat.files]); return; }
  const d = draftOf(id), next = { text: bothTexts(text, d.text), files: [...files, ...d.files] };
  drafts.set(id, next);
  store("draft:" + id, next.text || null);
}

// ---------------------------------------------------------------- chats list
async function loadChats() {
  const r = await api("GET", "/api/chats");
  ui.chat.available = r.available;
  ui.chat.waiting = new Set(r.waiting || []);
  if (ui.chat.id) { // the user already started a chat while the list was loading: keep it
    ui.chat.list = [...ui.chat.list, ...r.chats.filter((c) => !ui.chat.list.some((x) => x.id === c.id))];
    renderChatSelect();
    return;
  }
  ui.chat.list = r.chats;
  const saved = store(chatKey());
  const list = visibleChats();
  const id = list.some((c) => c.id === saved) ? saved : (list[0] || {}).id || null;
  if (id) await openChat(id, { quiet: true });
  else { setChatId(null); ui.chat.meta = null; ui.chat.messages = []; syncAgent(); renderChatSelect(); renderChat(); renderPickers(); }
  paintChatDot(r.running);
}

// the dot on the Claude button in the top bar: a reply running, or Claude waiting for the user
function paintChatDot(running) {
  if (running) ui.chat.busy = running;   // every chat replying now, as the server last said
  paintChatToggle();
  if (ui.w.chat) renderChatSelect();   // each chat's own sign in the list
}

// the latest call wins: an older one answering late must not bring its chat back. A refresh of the
// shown chat (a reply ended) yields to a switch already under way: ui.chat.id still names the old chat
// until the switch lands, so refreshing it then would reopen the chat the user just left
let openSeq = 0, opening = null;
async function openChat(id, { quiet = false, refresh = false, again = 0 } = {}) {
  if (refresh && opening && opening !== id) return;
  const seq = ++openSeq;
  opening = id;
  const evAt = ui.chat.evCount || 0;   // the shown chat's events so far
  let r;
  try { r = await api("GET", "/api/chats/" + id); }
  catch (e) { // deleted elsewhere: fall back to whatever is left
    if (seq !== openSeq) return;
    opening = null;
    if (e.status !== 404) { if (!refresh) toast(e.message); return; }   // it is still there: the server could not answer
    store(chatKey(), null);
    const list = await api("GET", "/api/chats");
    ui.chat.list = list.chats;
    if (list.chats.length && list.chats[0].id !== id) return openChat(list.chats[0].id, { quiet });
    if (ui.chat.id) {   // what was typed there is not deleted with it
      const own = $("#chat-input").value, files = ui.chat.files;
      fillBox("", []);
      setChatId(null);
      putBack(null, own, files);
    }
    ui.chat.meta = null; ui.chat.messages = []; ui.chat.running = false;
    renderChatSelect(); renderChat(); renderComposerState(); renderPickers();
    return;
  }
  if (seq !== openSeq) return;
  opening = null;
  // the shown chat's events came in while this answer was on its way: it is older than what they drew (a question
  // card, a step), and taking it wiped them, leaving "Working…" and nothing (CI, 2026-12-02). Asked again instead,
  // a few times at most: a reply streaming fast always has more on the way
  if (id === ui.chat.id && (ui.chat.evCount || 0) !== evAt && again < 5) return openChat(id, { quiet, refresh, again: again + 1 });
  // a card still waiting keeps what was picked and typed in it while another chat is looked at
  if (ui.chat.id !== id) for (const [k, el] of askEls) if (el._status !== "pending") askEls.delete(k);
  setUnread(id, false);   // opened: its reply is seen
  setChatId(id);
  ui.chat.meta = r.chat;
  ui.chat.messages = r.messages;
  ui.chat.running = r.running;
  ui.chat.live = r.running ? { blocks: (r.live && r.live.blocks) || [], started_at: r.live && r.live.started_at, status: r.live && r.live.status,
    status_kind: r.live && r.live.status_kind, status_data: (r.live && r.live.status_data) || {} } : null;
  ui.chat.queue = (r.live && r.live.queue) || [];
  if (r.available !== undefined) ui.chat.available = r.available;
  syncAgent();
  store(chatKey(), id);
  renderChatSelect();
  if (!quiet || chatShown()) renderChat();
  renderComposerState();
  renderPickers();
  renderTasks();
  renderQueue();
}

let reloadTimer = 0;
function reloadChat() {
  clearTimeout(reloadTimer);
  reloadTimer = setTimeout(() => ui.chat.id && openChat(ui.chat.id, { quiet: !chatShown(), refresh: true }), 30);
}

// the events (re)connected (app.js connect): what they told before reached this page is fetched, the chat shown
// and which chats reply or wait now. A message sent before they connected showed "Working…" and nothing more.
async function chatCatchUp() {
  try {
    const r = await api("GET", "/api/chats");
    ui.chat.list = [...r.chats, ...ui.chat.list.filter((c) => !r.chats.some((x) => x.id === c.id))];
    ui.chat.waiting = new Set(r.waiting || []);
    paintChatDot(r.running);
    if (ui.chat.id) await openChat(ui.chat.id, { quiet: !chatShown(), refresh: true });
  } catch (e) { /* the connection went again: its next open catches up */ }
}

async function createChat(settings = chatSettings()) {
  // in Job search a new chat works in the tool's folder (its modes and scripts load there); anywhere
  // else in Resume Studio's data folder, where it can do everything the window can
  const c = W.ws === "jobs" && jobsReady()
    ? (await api("POST", "/api/jobs/chat", { ...settings, title: jobsTool().name })).chat
    : await api("POST", "/api/chats", settings);
  ui.chat.list = [c, ...ui.chat.list];
  return c;
}

let makingChat = false;
async function newChat(settings) {
  const m = ui.chat.meta;
  // the open chat is still empty: it is the new one (each press used to leave another empty chat in the list)
  if (!settings && ui.chat.id && m && !m.archived && !m.session_id && !m.fork && !ui.chat.running && !ui.chat.messages.some((x) => !x.unsent)
    && inToolFolder(m) === (W.ws === "jobs" && jobsReady())) { $("#chat-input").focus(); return true; }
  if (makingChat) return false;
  makingChat = true;
  try {
    const c = await createChat(settings);
    await openChat(c.id);
    $("#chat-input").focus();
    return true;
  } catch (e) { toast(e.message); return false; }
  finally { makingChat = false; }
}

async function deleteChat() {
  if (!ui.chat.id) return;
  if (!(await modal({ title: t("Delete this chat?"), message: t("This permanently deletes the agent's session and this app's copy."), ok: t("Delete"), danger: true }))) return;
  try {
    const r = await api("DELETE", "/api/chats/" + ui.chat.id);
    if (r.note) toast(r.note, { ms: 8000 });
    ui.chat.list = r.chats;
    fillBox("", []);   // its draft goes with it
    const next = visibleChats()[0];
    if (next) await openChat(next.id);
    else { setChatId(null); ui.chat.meta = null; ui.chat.messages = []; store(chatKey(), null); renderChatSelect(); renderChat(); renderPickers(); renderTasks(); }
  } catch (e) { toast(e.message); }
}

async function archiveChat() {
  if (!ui.chat.id) return;
  try {
    const r = await api("POST", `/api/chats/${ui.chat.id}/archive`);
    ui.chat.list = r.chats;
    ui.chat.meta = r.chat;
    renderChatSelect();
    renderChat();   // no rewinding in an archived chat
    renderComposerState();
  } catch (e) { toast(e.message); }
}

async function renameChat(title) {
  if (!ui.chat.id) return;
  const name = title || await modal({ title: t("Rename this chat"), input: ui.chat.meta.title || "", max: 200, ok: t("Save") });
  if (!name) return;
  try {
    ui.chat.meta = await api("PUT", "/api/chats/" + ui.chat.id, { title: name });
    const i = ui.chat.list.findIndex((c) => c.id === ui.chat.id);
    if (i >= 0) ui.chat.list[i] = ui.chat.meta;
    renderChatSelect();
  } catch (e) { toast(e.message); }
}

// one chat for the three workspaces (docs/LAYOUT.md): every chat is listed everywhere, and the open one
// stays open when the workspace changes. A chat runs either in Resume Studio's data folder or in a
// connected tool's folder (career-ops), which is fixed when it starts; the list keeps the two apart.
function visibleChats() { return ui.chat.list; }
const chatKey = () => "chat";
const inToolFolder = (c) => !!(c && c.workspace && c.workspace !== "autofill");   // "autofill": an Applying chat from before, in the data folder

// the open chat, or a fresh one where there is none (the switch of workspace keeps it)
function chatForWorkspace() {
  renderComposerState();
  if (!ui.chat.messages.length && !ui.chat.running) renderChat();   // the empty chat's suggestions follow the workspace
}

// what a chat is doing, as a sign left of its title (as Claude Code's session list does): Claude replying, Claude
// waiting for the user (a permission, a question, a plan), or a reply that ended while the user was in another chat
function chatState(id) {
  if (ui.chat.waiting.has(id)) return "waiting";
  if ((ui.chat.busy || []).includes(id) || (id === ui.chat.id && ui.chat.running)) return "running";
  return chatUnread().has(id) ? "unread" : "";
}
const CHAT_STATES = { running: "{agent} is replying", waiting: "{agent} is waiting for you", unread: "A new reply you haven't seen" };
const chatStateText = (state, id) => t(CHAT_STATES[state], { agent: agentShortOf(id) });
function chatMark(state, id) {
  if (!state) return null;
  if (state === "idle") return h("span", { class: "chat-mark idle", "aria-hidden": "true" });
  return h("span", { class: "chat-mark " + state, title: chatStateText(state, id), "aria-label": chatStateText(state, id) });
}
// replies that ended in a chat the user wasn't in, kept per viewer until that chat is opened
function chatUnread() {
  if (!ui.chat.unread) { try { ui.chat.unread = new Set(JSON.parse(store("chat-unread") || "[]")); } catch (_) { ui.chat.unread = new Set(); } }
  return ui.chat.unread;
}
function setUnread(id, on) {
  const u = chatUnread();
  if (on === u.has(id)) return;
  if (on) u.add(id); else u.delete(id);
  store("chat-unread", u.size ? JSON.stringify([...u]) : null);
}

function renderChatSelect() {
  const sel = ui.w.chat;
  const list = visibleChats();
  sel.disabled = !list.length;
  const mixed = list.some(inToolFolder) && list.some((c) => !inToolFolder(c));
  // chats on more than one agent: each says which (a chat's agent never changes once it has begun)
  const agentOfChat = (c) => c.agent || (c.session_id ? "claude" : chatSettings().agent);
  const manyAgents = new Set(list.map(agentOfChat)).size > 1;
  const opt = (c) => {
    const state = chatState(c.id);
    return { value: c.id, label: (c.archived ? t("Archived") + " · " : "") + (c.title || t("New chat")), group: mixed ? (inToolFolder(c) ? t("In {name}'s folder", { name: chatPlace(c) }) : "Resume Studio") : undefined,
      hint: manyAgents ? `${agentOf(agentOfChat(c)).short} · ${relTime(c.updated)}` : relTime(c.updated),       // every chat has its sign, the quiet ones too: a slot left empty read as something missing (user, 2026-12-29)
      mark: () => chatMark(state || "idle", c.id), tip: state ? chatStateText(state, c.id) : undefined };
  };
  sel.setOptions([...list.filter((c) => !inToolFolder(c)), ...list.filter(inToolFolder)].map(opt), ui.chat.id);
  $("#chat-more").disabled = !ui.chat.id;
}
// what can be done to the open chat; deleting is not one press away from "new chat"
function openChatMenu(anchor) {
  const archived = !!(ui.chat.meta || {}).archived;
  openMenu(anchor, [
    { icon: "pen", label: t("Rename this chat"), onClick: () => renameChat() },
    { icon: "archive", label: archived ? t("Restore this chat") : t("Archive this chat"), onClick: archiveChat },
    "sep",
    { icon: "trash", label: t("Delete this chat"), danger: true, onClick: deleteChat },
  ], { align: "end" });
}
const chatPlace = (c) => (jobsReady() && c.workspace === (J.data.status.tool || {}).id ? jobsTool().name : c.workspace);

// what the window shows outside the resume, in one line: above the composer, and sent with every
// message so "this company" means the one open (the subset and entry go as they always did)
function screenLine() {
  if (W.ws === "jobs") {
    if (!jobsReady()) return jobsTool().name;
    const a = webUp() ? webApp() : null;
    return a ? t("{name}'s page for {job}", { name: jobsTool().name, job: [a.company, a.role].filter(Boolean).join(" — ") })
      : t("{name}'s interface", { name: jobsTool().name });
  }
  if (W.ws === "plan") return planLine();
  if (W.ws === "interview") return interviewLine();
  if (isPluginWs()) return pluginScreenLine();
  if (W.ws === "fill") {
    const p = H.page;
    if (p && p.kind === "platform") return t("your profile on {site}", { site: platformName(p.id) });
    if (p && p.kind === "company") return t("the company {name}", { name: (huntCompany(p.id) || {}).name || p.id });
    if (p && p.kind === "app") {
      const a = ((H.data && H.data.applications) || []).find((x) => x.id === p.id);
      return a ? t("the application {job}", { job: `${(huntCompany(a.company) || {}).name || a.company} / ${a.role}` }) : p.id;
    }
    return t("the {table} table in Applying", { table: t(HUNT_TABS[H.tab]) });
  }
  if (ui.sel.kind === "posting" && J.detail) return t("the posting {job}", { job: [J.detail.company, J.detail.role].filter(Boolean).join(" — ") || J.detail.id });
  return "";
}

function paintTimes() {
  for (const el of document.querySelectorAll("#chat-log .mt-time[data-at]")) {
    const s = relTime(Number(el.dataset.at));
    if (el.textContent !== s) el.textContent = s;
  }
  if (chatShown()) renderChatSelect();   // the list's times too
}

// ---------------------------------------------------------------- transcript
function renderChat() {
  const log = $("#chat-log");
  // redrawing the chat on screen (a reply ended, a chat event): it is built aside and only what changed is put in,
  // so rows the user opened stay open, selected text stays selected, and a user who scrolled up to read stays where
  // they were; another chat starts at its end
  const same = log.dataset.chat === String(ui.chat.id);
  const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 80, top = log.scrollTop;
  const next = h("div");
  buildChat(next);
  if (same) { keepOpened(log, next); patchKids(log, next); } else log.replaceChildren(...next.childNodes);
  log.dataset.chat = String(ui.chat.id);
  ui.chat.liveEl = ui.chat.running ? log.lastElementChild : null;   // the reply under way is always last
  log.scrollTop = same && !nearBottom ? top : log.scrollHeight;
}
function buildChat(log) {
  if (!ui.chat.messages.length && !ui.chat.running && W.ws === "fill") { log.append(fillWelcome()); return; }
  if (!ui.chat.messages.length && !ui.chat.running && W.ws === "plan") { log.append(planWelcome()); return; }
  if (!ui.chat.messages.length && !ui.chat.running && W.ws === "interview") { log.append(interviewWelcome()); return; }
  if (!ui.chat.messages.length && !ui.chat.running && isPluginWs()) { log.append(pluginWelcome()); return; }
  if (!ui.chat.messages.length && !ui.chat.running && W.ws === "jobs" && jobsReady() && (!ui.chat.id || inToolFolder(ui.chat.meta))) {
    const name = jobsTool().name;
    const suggest = [
      t("Scan job boards for new postings that fit me"), t("Where do my applications stand, and what should I do next?"),
      t("Which follow-ups are due this week?"), t("Compare the postings I'm most interested in"),
    ];
    log.append(h("div", { class: "chat-welcome" },
      h("div", { class: "t" }, t("Work with {name} and {agent}", { name, agent: agentOf().short })),
      h("div", null, ui.chat.available ? t("These chats run in {name}'s folder: {agent} follows its modes and scripts, and still edits your resume when you ask. “All of {name}” above lists every mode.", { name, agent: agentOf().short }) : missingAgentText()),
      ui.chat.available && h("div", { class: "suggest" }, suggest.map((s) => h("button", { onclick: () => sendChat(s) }, s)))));
    return;
  }
  if (!ui.chat.messages.length && !ui.chat.running) {
    const roots = (doc().settings || {}).project_roots || [];
    const suggest = [
      roots.length ? t("Look at my project folders ({folders}) and pick the projects most worth putting on my resume; don't change anything until I confirm", { folders: roots.join(", ") }) : t("Help me add a new experience, one question at a time"),
      langs().length > 1 ? t("Check every language version: which entries lack a language, which bullets run past one line") : t("Check whether the current subset claims anything the fact layer doesn't support"),
      t("Get the current subset onto one page: adjust the layout first, then tighten the wording"),
      t("Check whether the current subset claims anything the fact layer doesn't support"),
    ].filter((s, i, a) => a.indexOf(s) === i);
    log.append(h("div", { class: "chat-welcome" },
      h("div", { class: "t" }, t("Work on your resume with {agent}", { agent: agentOf().short })),
      h("div", null, ui.chat.available ? t("This is {tool}: it can read and edit your resume data and use your installed skills, and the preview refreshes after each change. Type / for commands and skills.", { tool: agentOf().name }) : missingAgentText()),
      ui.chat.available && h("div", { class: "suggest" }, suggest.map((s) => h("button", { onclick: () => sendChat(s) }, s)))));
    return;
  }
  ui.chat.messages.forEach((m, i) => log.append(messageEl(m, i)));
  if (ui.chat.running) log.append(messageEl({ role: "assistant", blocks: (ui.chat.live || {}).blocks || [], live: true }));
  else { const review = aiReviewEl(ui.chat.id); if (review) log.append(review); }   // what the AI changed, to keep or undo
}

// Put a freshly built tree into the one on screen, changing only what differs. Text that only grew is appended to,
// so a selection in it (or anywhere unchanged) survives the stream. Controls that differ are swapped whole, since
// their click handlers belong to the new build.
const SWAP_WHOLE = new Set(["BUTTON", "INPUT", "TEXTAREA", "SELECT", "A", "IMG", "svg"]);
function patchNode(a, b) {
  if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName) { a.replaceWith(b); return; }
  if (a.nodeType === Node.TEXT_NODE) {
    if (a.data === b.data) return;
    if (b.data.startsWith(a.data)) a.appendData(b.data.slice(a.data.length)); else a.data = b.data;
    return;
  }
  if (a.nodeType !== Node.ELEMENT_NODE) { if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue; return; }
  if (a.isEqualNode(b)) return;
  // a card (permission, question, plan) is one unit: the same card in the same state stays as the user left it
  if (a.dataset.ask || b.dataset.ask) {
    if (a.dataset.ask !== b.dataset.ask || a._status !== b._status) a.replaceWith(b);
    return;
  }
  if (a.dataset.review || b.dataset.review) {   // the AI's changes to review (app.js aiReviewEl): same list, same node
    if (a.dataset.review !== b.dataset.review) a.replaceWith(b);
    return;
  }
  if (SWAP_WHOLE.has(a.nodeName)) { a.replaceWith(b); return; }
  for (const { name } of [...a.attributes]) if (!b.hasAttribute(name)) a.removeAttribute(name);
  for (const { name, value } of [...b.attributes]) if (a.getAttribute(name) !== value) a.setAttribute(name, value);
  patchKids(a, b);
}
function patchKids(a, b) {
  const [olds, news] = [[...a.childNodes], [...b.childNodes]];
  news.forEach((n, i) => { if (olds[i]) patchNode(olds[i], n); else a.append(n); });
  olds.slice(news.length).forEach((o) => o.remove());
}

function filesEl(files) {
  if (!files || !files.length) return null;
  return h("div", { class: "msg-files" }, files.map((f) => f.image
    ? h("a", { class: "mf-img", href: f.preview || fileUrl(f.path), target: "_blank", title: f.name, onclick: (e) => { e.preventDefault(); openImage(f.preview || fileUrl(f.path), f.name); } },
      h("img", { src: f.preview || fileUrl(f.path), alt: f.name, loading: "lazy" }))
    : h("span", { class: "mf-file", title: f.path }, icon("file"), h("span", null, f.name))));
}

function openImage(src, name) {
  const root = $("#modal-root"), from = document.activeElement;
  const close = () => { root.replaceChildren(); document.removeEventListener("keydown", onKey, true); if (from && from.isConnected) from.focus({ preventScroll: true }); };
  const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  document.addEventListener("keydown", onKey, true);
  const x = h("button", { type: "button", class: "btn icon img-close", title: t("Close"), onclick: close }, icon("x"));
  root.replaceChildren(h("div", { class: "modal-back img-view", role: "dialog", "aria-modal": "true", "aria-label": name, onmousedown: (e) => { if (!x.contains(e.target)) close(); } },
    h("img", { src, alt: name }), x));
  x.focus();
}

function messageEl(m, index) {
  if (m.role === "user") {
    // a button's message: its name as a chip (an internal action id is never shown: "rewrite" was, 2026-12-17)
    const action = m.meta && [m.meta.action, m.meta.polish && "polish"].find((a) => a && a in AI_LABELS);
    // under the message, like Claude Code: time · copy · rewind · fork
    const tools = index != null && h("div", { class: "msg-tools" },
      m.at && h("span", { class: "mt-time", "data-at": m.at, title: new Date(m.at * 1000).toLocaleString(LOCALE) }, relTime(m.at)),
      h("button", { type: "button", class: "btn icon sm ghost", title: t("Copy"), onclick: () => copyText(m.text) }, icon("copy")),
      // only agents that can resume from the middle of a conversation (Claude Code, Codex) go back past the first message
      (agentOf().fork || index === 0) && !(ui.chat.meta || {}).archived && h("button", { type: "button", class: "btn icon sm ghost", title: t("Go back to before this message (rewind): removes it and everything after, so you can edit and resend"), onclick: () => rewindAt(index) }, icon("rewind")),
      (agentOf().fork || index === 0) && h("button", { type: "button", class: "btn icon sm ghost", title: t("Fork: a new chat that stops just before this message; this chat stays as it is"), onclick: () => forkAt(index) }, icon("fork")));
    return h("div", { class: "msg-user-wrap" + (action ? " is-action" : "") },
      h("div", { class: "msg-user" + (action ? " is-action" : "") }, action ? h("div", { class: "msg-action" }, icon("sparkle"), t(AI_LABELS[action])) : null,
        filesEl(m.files), m.text ? h("div", { class: "msg-text" }, m.text) : null),
      tools);
  }
  const el = h("div", { class: "msg-ai" });
  // two or more steps in a row fold into one summary line, like Claude Code (opened, each step is its own row)
  const runs = [];
  for (const b of m.blocks || []) {
    const last = runs[runs.length - 1];
    if (groupable(b) && Array.isArray(last)) last.push(b);
    else runs.push(groupable(b) ? [b] : b);
  }
  runs.forEach((b) => {
    if (Array.isArray(b)) el.append(...(b.length > 1 ? [toolGroupEl(b)] : b.map(toolEl)));
    else if (b.type === "text") el.append(h("div", { class: "md", html: md(b.text) }));
    else if (b.type === "thinking") el.append(h("details", { class: "thought", "data-key": "thought:" + String(b.text || "").slice(0, 60) }, h("summary", null, t("Thinking")), h("div", { class: "md", html: md(b.text) })));
    else if (b.type === "tool") el.append(toolEl(b));
    else if (b.type === "ask") el.append(askEl(b));
    else if (b.type === "note") el.append(h("div", { class: "msg-divider" }, h("span", null, b.text)));
  });
  const blocks = m.blocks || [];
  const waitingOnUser = blocks.some((b) => b.type === "ask" && b.status === "pending");
  const stalled = m.live && ui.chat.live && ui.chat.live.status;   // retrying / unreachable: shown even after text
  if (m.live && !waitingOnUser && (stalled || !blocks.length || blocks[blocks.length - 1].type !== "text")) {
    el.append(workingEl());
  }
  if (m.error) el.append(h("div", { class: "msg-error" }, m.error));
  if (m.error && isLoginError(m.error)) el.append(loginHelpEl());
  if (m.cancelled) el.append(h("div", { class: "msg-note" }, t("Stopped")));
  // under a finished reply, like Claude Code: how long it took · copy the reply
  const text = blocks.filter((b) => b.type === "text").map((b) => b.text).join("\n\n").trim();
  if (!m.live && (text || m.took)) {
    el.append(h("div", { class: "msg-tools ai-tools" },
      m.took ? h("span", { class: "mt-time", title: t("Time this reply took") }, t("Took {time}", { time: fmtDuration(m.took) })) : null,
      text ? h("button", { type: "button", class: "btn icon sm ghost", title: t("Copy reply"), onclick: () => copyText(text) }, icon("copy")) : null));
  }
  return el;
}
const fmtDuration = (secs) => {
  const s = Math.max(0, Math.floor(secs));
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`
    : `${Math.floor(s / 3600)}h ${String(Math.floor(s / 60) % 60).padStart(2, "0")}m`;
};

// a reply still going, like Claude Code: a glyph that keeps changing and the time so far, so a long step
// never looks stuck. Both change from script, so they go on with Windows' animations off (which stops CSS ones)
const WORK_GLYPHS = ["·", "✢", "✳", "✶", "✻", "✽", "✻", "✶", "✳", "✢"];
let workTimer = 0;
// Under it, when the agent says it is retrying or its service can't be reached (core/netcheck.py), one line
// that says so: "Working…" alone hid a dead connection for minutes (2026-11-15).
function workingEl() {
  const el = h("div", { class: "working", "aria-label": t("{agent} is thinking", { agent: agentOf().short }) },
    h("span", { class: "wk-g", "aria-hidden": "true" }), h("span", { class: "wk-t" }),
    h("div", { class: "wk-status", role: "status", hidden: true }));
  paintWorking(el);
  if (!workTimer) workTimer = setInterval(tickWorking, 120);
  return el;
}
function tickWorking() {
  const els = document.querySelectorAll(".working");
  if (!els.length) { clearInterval(workTimer); workTimer = 0; return; }
  els.forEach(paintWorking);
}
// Use this reply's server start, including after reopening or leaving the queue.
function workStart() {
  if (ui.chat.live && ui.chat.live.started_at) return ui.chat.live.started_at * 1000;
  const u = ui.chat.messages.findLast((m) => m.role === "user");
  if (u && u.at) return u.at * 1000;
  const live = ui.chat.live || (ui.chat.live = { blocks: [] });
  if (!live.started_at) live.started_at = Date.now() / 1000;
  return live.started_at * 1000;
}
function paintWorking(el) {
  const now = Date.now(), time = fmtDuration((now - workStart()) / 1000);
  const text = ui.chat.thinking ? t("Thinking… ({time} · {n} tokens)", { time, n: fmtK(ui.chat.thinking) }) : t("Working… ({time})", { time });
  const g = WORK_GLYPHS[Math.floor(now / 120) % WORK_GLYPHS.length];
  const [ge, te, se] = el.children;
  if (ge.textContent !== g) ge.textContent = g;
  if (te.textContent !== text) te.textContent = text;
  const live = ui.chat.live || {};
  const status = live.status || "", kind = status ? live.status_kind || "" : "";
  // redrawn only when it changes (this runs every tick): a sign-in wait carries its way to the sign-in page
  if (se && se.dataset.key !== status + "|" + kind) {
    se.dataset.key = status + "|" + kind;
    se.hidden = !status;
    se.classList.toggle("signin", kind === "signin" || kind === "control");
    // the user's say over the chat's browser tab, the same as the bar on the page (core/handoff.py)
    const control = (action) => api("POST", "/api/browser/control", { chat: ui.chat.id, action }).catch((e) => toast(e.message));
    se.replaceChildren(h("span", { class: "wk-status-t" }, status),
      kind === "signin" ? h("span", { class: "wk-status-acts" },
        h("button", { class: "btn sm primary", title: t("Hand the page back to the AI to continue."), onclick: () => control("give") }, icon("check"), t("I've signed in")),
        h("button", { class: "btn sm", onclick: () => api("POST", "/api/browser/start", {}).catch((e) => toast(e.message)) }, icon("external"), t("Show the sign-in page")),
        h("button", { class: "linkish", title: t("For a site that refuses to sign in (a code that never arrives): the same browser, not controlled by Resume Studio"),
          onclick: () => signInMode((live.status_data || {}).url) }, t("No code arriving?")))
      : kind === "control" ? h("span", { class: "wk-status-acts" },
        h("button", { class: "btn sm primary", title: t("The AI continues from the page as you leave it."), onclick: () => control("give") }, t("Hand back to AI")),
        h("button", { class: "btn sm", onclick: () => api("POST", "/api/browser/start", {}).catch((e) => toast(e.message)) }, icon("external"), t("Show the browser")))
      : "");
  }
}

// Errors that mean the agent's command itself isn't signed in. A fixed check, not the agent:
// it can't answer while it is signed out, so the window says what is wrong and how to fix it.
const LOGIN_ERROR = /failed to authenticate|oauth|not (logged|signed) in|run \/login|invalid api key|authentication_error|api error: 401|no auth type|auth_required|authentication required|unauthorized|missing api key|api key (is )?(missing|not set)/i;
const isLoginError = (text) => LOGIN_ERROR.test(String(text || ""));

// the chat's agent isn't installed: what to run
function missingAgentText() {
  const a = agentOf();
  if (a.protocol === "claude") return t("The claude command was not found. Install Claude Code and sign in first.");
  return `${t("The {cmd} command was not found. Install {name} and sign in first.", { cmd: a.exe, name: a.name })} ${a.install ? t("Install: {cmd}", { cmd: a.install }) : ""}`;
}

function loginHelpEl() {
  const a = agentOf();
  if (a.protocol !== "claude") {
    return h("div", { class: "msg-help" },
      h("div", { class: "mh-title" }, icon("alert"), t("{tool} (the command line) isn't signed in", { tool: a.name })),
      h("div", { class: "md", html: md(t("This chat runs the `{cmd}` command, which keeps its own sign-in. It isn't signed in, or its sign-in has expired, so {agent} can't answer until it signs in again.", { cmd: a.exe, agent: a.short })) }),
      a.login && h("div", { class: "md", html: md(t("To fix it: {how} Then send your message here again.", { how: a.login })) }),
      loginButton(a));
  }
  return h("div", { class: "msg-help" },
    h("div", { class: "mh-title" }, icon("alert"), t("Claude Code (the command line) isn't signed in")),
    h("div", { class: "md", html: md(t("This chat runs the `claude` command, which signs in on its own, separately from the Claude app. Its sign-in has expired (for example after switching accounts or not using it for a while), so Claude can't answer until it signs in again.")) }),
    h("div", { class: "md", html: md(t("To fix it: open a terminal, run `claude`, type `/login` and finish signing in in the browser. Then send your message here again.")) }),
    loginButton(a));
}

function loginButton(a) {
  if (!a.can_login) return null;
  return h("div", { class: "mh-acts" },
    h("button", { class: "btn sm primary", onclick: (e) => openAgentLogin(e.currentTarget) }, icon("external"), t("Sign in to {tool} in a terminal", { tool: a.name })));
}

// one the reply was stopped in, or whose result never came, is neither done nor failed
const statusEl = (status) => status === "running" ? h("span", { class: "st running" }) : status === "error" ? h("span", { class: "st error" }, icon("x"))
  : status === "cancelled" || status === "unknown" ? h("span", { class: "st halted", title: status === "cancelled" ? t("Stopped") : t("No result received") }, icon("minus"))
  : h("span", { class: "st done" }, icon("check"));

// a file edit as Claude Code shows it: removed lines in red, added in green
const diffLines = (text, cls, mark, max) => {
  const lines = String(text || "").replace(/\n$/, "").split("\n");
  return [...lines.slice(0, max).map((l) => h("span", { class: cls }, mark + l + "\n")),
    lines.length > max ? h("span", { class: "more" }, t("… {n} more line", { n: lines.length - max }, "… {n} more lines") + "\n") : null];
};
const lineCount = (s) => (s ? String(s).replace(/\n$/, "").split("\n").length : 0);
function editStats(inp) {
  if (inp.edits) return inp.edits.reduce((a, e) => [a[0] + lineCount(e.new), a[1] + lineCount(e.old)], [0, 0]);
  if (inp.content !== undefined) return [inp.lines || lineCount(inp.content), 0];
  if (inp.diff) { const ls = inp.diff.split("\n"); return [ls.filter((l) => /^\+(?!\+\+)/.test(l)).length, ls.filter((l) => /^-(?!--)/.test(l)).length]; }
  return null;
}
function toolBody(tool) {
  const inp = tool.input || {};
  const out = [];
  if (inp.command) out.push(h("pre", { class: "trow-cmd" }, h("span", { class: "trow-io" }, "$ "), inp.command));
  if (inp.edits) out.push(h("pre", { class: "ask-diff trow-diff" }, inp.edits.map((e) => [diffLines(e.old, "del", "− ", 40), diffLines(e.new, "add", "+ ", 40)])));
  else if (inp.content !== undefined) out.push(h("pre", { class: "ask-diff trow-diff" }, diffLines(inp.content, "add", "+ ", 60)));
  else if (inp.diff) out.push(h("pre", { class: "ask-diff trow-diff" }, inp.diff.split("\n").slice(0, 200).map((l) =>
    h("span", { class: /^\+(?!\+\+)/.test(l) ? "add" : /^-(?!--)/.test(l) ? "del" : /^@@/.test(l) ? "more" : "" }, l + "\n"))));
  if (tool.steps && tool.steps.length) {
    const hidden = (tool.step_count || 0) - tool.steps.length;
    out.push(h("div", { class: "trow-steps" }, hidden > 0 && h("div", { class: "trow-step more" }, t("… {n} earlier step", { n: hidden }, "… {n} earlier steps")),
      tool.steps.map((s) => h("div", { class: "trow-step" }, statusEl(s.status), h("span", { class: "tn" }, toolName(s.name)), h("span", { class: "th", title: s.hint || "" }, shortHint(s.hint))))));
  }
  // a successful edit's "file updated" line says nothing the diff doesn't; its errors still show
  const quiet = (inp.edits || inp.content !== undefined || inp.diff) && tool.status !== "error";
  if (tool.result && !quiet) out.push(h("pre", { class: inp.command ? "trow-out" : null }, tool.result));
  return out;
}
// a step that folds into a group: browser steps (what Claude did on a site for you) stay one by one
const groupable = (b) => b.type === "tool" && !(b.input && b.input.browser);

// what a group of steps did, in words: "Read 2 files, edited 1 file, ran 3 commands"
const GROUP_KINDS = [
  [["Read", "NotebookRead"], (n) => t("read {n} file", { n }, "read {n} files")],
  [["Edit", "MultiEdit", "Write", "NotebookEdit"], (n) => t("edited {n} file", { n }, "edited {n} files")],
  [["Bash", "PowerShell"], (n) => t("ran {n} command", { n }, "ran {n} commands")],
  [["Grep", "Glob"], (n) => t("searched {n} time", { n }, "searched {n} times")],
  [["WebFetch", "WebSearch"], (n) => t("looked at {n} web page", { n }, "looked at {n} web pages")],
  [["Task", "Agent"], (n) => t("ran {n} subtask", { n }, "ran {n} subtasks")],
];
function groupSummary(tools) {
  const parts = [];
  let rest = tools.length;
  for (const [names, say] of GROUP_KINDS) {
    const n = tools.filter((x) => names.includes(x.name)).length;
    if (n) { parts.push(say(n)); rest -= n; }
  }
  if (rest) parts.push(parts.length ? t("{n} other step", { n: rest }, "{n} other steps") : t("{n} step", { n: rest }, "{n} steps"));
  const text = parts.join(t(", "));
  return text.charAt(0).toLocaleUpperCase() + text.slice(1);
}
function toolGroupEl(tools) {
  const running = tools.find((x) => x.status === "running");
  const failed = tools.filter((x) => x.status === "error").length;
  const stats = tools.map((x) => editStats(x.input || {})).filter(Boolean).reduce((a, s) => [a[0] + s[0], a[1] + s[1]], [0, 0]);
  return h("details", { class: "tool-group", "data-key": "group:" + tools[0].id },
    h("summary", null, statusEl(running ? "running" : failed ? "error" : (tools.find((x) => x.status !== "done") || tools[0]).status),
      h("span", { class: "tg-main" },
        h("span", { class: "tg-t" }, groupSummary(tools)),
        failed ? h("span", { class: "tg-fail" }, t("{n} failed", { n: failed }, "{n} failed")) : null,
        (stats[0] || stats[1]) ? h("span", { class: "trow-stat" }, stats[0] ? h("span", { class: "add" }, "+" + stats[0]) : null, stats[1] ? h("span", { class: "del" }, "−" + stats[1]) : null) : null,
        // while it runs, the step under way, on its own line
        running ? h("span", { class: "tg-now", title: running.hint || "" }, `${toolName(running.name)} ${shortHint(running.hint)}`) : null)),
    h("div", { class: "tg-list" }, tools.map(toolEl)));
}

function toolEl(tool) {
  const st = statusEl(tool.status);
  const step = tool.input && tool.input.browser;
  if (step) return browserStepEl(tool, step, st);
  const stats = editStats(tool.input || {});
  const steps = tool.step_count || 0;
  const last = tool.status === "running" && tool.steps && tool.steps[tool.steps.length - 1];
  const body = toolBody(tool);
  return h("details", { class: "tool", "data-key": "tool:" + tool.id },
    h("summary", null, st, h("span", { class: "tn", title: toolName(tool.name) }, toolName(tool.name)),
      h("span", { class: "th", title: tool.hint || "" }, last ? `${toolName(last.name)} ${shortHint(last.hint)}` : shortHint(tool.hint)),
      stats && h("span", { class: "trow-stat" }, stats[0] ? h("span", { class: "add" }, "+" + stats[0]) : null, stats[1] ? h("span", { class: "del" }, "−" + stats[1]) : null),
      steps > 0 && h("span", { class: "trow-stat" }, t("{n} step", { n: steps }, "{n} steps"))),
    ...body);
}

// ---- Resume Studio's browser (scripts/browser.py): each command as the step a person would describe
const clipText = (s, n = 60) => { s = String(s || "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; };

// what the action touched, from the command's answer (`target: button "Add position"`)
function stepTarget(step, result) {
  const m = /^target: \S+ "(.*)"$/m.exec(result || "");
  return m ? `“${clipText(m[1], 50)}”` : step.ref ? t("element {ref}", { ref: step.ref }) : "";
}

// a page by its site and the end of its path, which says which page it is: linkedin.com/…/details/experience
function stepWhere(url) {
  try {
    const u = new URL(url);
    const parts = u.pathname.split("/").filter(Boolean);
    const path = parts.length > 3 ? "/…/" + parts.slice(-2).join("/") : parts.length ? "/" + parts.join("/") : "";
    return clipText(u.hostname.replace(/^www\./, "") + path, 60);
  } catch (_) { return clipText(url, 60); }
}

const stepItemNames = {};   // "site:change id" -> its name, seen while it was pending
function stepLabel(s, result) {
  const what = stepTarget(s, result);
  const site = (s.site && (((F.sites || []).find((x) => x.id === s.site) || {}).name || SITE_NAMES[s.site])) || s.site || "";
  // the change by its name; once pushed it leaves the site's pending list, so the name is remembered,
  // and a profile field is named from its id when the step is first drawn after that
  const item = () => {
    const key = `${s.site}:${s.id}`;
    const v = s.site && F.view[s.site];
    const it = v && (v.pending || []).find((i) => i.id === s.id);
    if (it) return (stepItemNames[key] = pushLabel(it));
    if (stepItemNames[key]) return stepItemNames[key];
    const [sec, field] = String(s.id || "").split(".");
    return sec === "basics" && field ? fieldName("basics", field) : sec === "skills" ? t("Skills") : s.id;
  };
  switch (s.cmd) {
    case "open": return [s.url && /^https?:\/\/[^$]+$/.test(s.url) ? t("Open {where}", { where: stepWhere(s.url) }) : t("Open a page")];
    case "snapshot": return [s.part === "dialog" ? t("Read the dialog") : s.part === "part" ? t("Read part of the page") : t("Read the page")];
    case "text": return [t("Read the page's text")];
    case "click": return [t("Click {what}", { what })];
    case "hover": return [t("Point at {what}", { what })];
    case "type": return [t("Type into {what}", { what }), s.text ? `“${clipText(s.text)}”` : ""];
    case "select": return [t("Choose {option} in {what}", { option: `“${clipText(s.option, 30)}”`, what })];
    case "press": return [t("Press {key}", { key: s.key })];
    case "scroll": return [t("Scroll the page")];
    case "upload": return [t("Upload {files}", { files: listOf((s.files || [])) })];
    case "screenshot": return [t("Take a screenshot")];
    case "tabs": return [t("Look at the open tabs")];
    case "tab": return [t("Switch to another tab")];
    case "back": return [t("Go back")];
    case "front": return [t("Show the browser")];
    case "sign-in": return [s.url && /^https?:\/\/[^$]+$/.test(s.url) ? t("Open {where} for you to sign in", { where: stepWhere(s.url) }) : t("Open a page for you to sign in")];
    case "profile": return [t("Send what {site} says to the window", { site })];
    case "signed-out": return [t("Ask you to sign in to {site}", { site })];
    case "extract": return [t("Try a read script on the page")];
    case "route": return [t("Record how to read {site}", { site })];
    case "sync": return [t("Check {site} for updates by the recorded route", { site })];
    case "recipe": return [t("Record how to make this kind of change on {site}", { site })];
    case "push": return [s.dry ? t("Fill in {item} by the recorded recipe, without saving", { item: item() }) : t("Make {item} by the recorded recipe", { item: item() })];
    case "report": return [{ doing: t("Start: {item}", { item: item() }), done: t("Done: {item}", { item: item() }),
      failed: t("Didn't work: {item}", { item: item() }), skipped: t("Skipped: {item}", { item: item() }) }[s.state] || item(), s.note || ""];
    default: return [t("Browser: {cmd}", { cmd: s.cmd })];
  }
}

// one Bash call can hold several browser actions (Claude batches them): one card, every action listed
function browserStepEl(tool, steps, st) {
  steps = Array.isArray(steps) ? steps : [steps];
  const labels = steps.map((s) => {
    const [label, detail] = stepLabel(s, steps.length === 1 ? tool.result : "");
    return [s.loop ? `${label} ${t("(repeated)")}` : label, detail];
  });
  const [label, detail] = labels[0];
  const shots = [...String(tool.result || "").matchAll(/saved: .*?[\\/](shot-\d+\.png)\s*$/gm)].map((m) => m[1]);
  const src = shots.length ? "/api/browser/shot/" + shots[shots.length - 1] : null;
  const last = steps[steps.length - 1];
  return h("div", { class: "tool-step" + (last.cmd === "report" ? " s-" + (last.state || "") : "") },
    // keyed like every other step, so one the user opened stays open when the chat is drawn again (keepOpened)
    h("details", { class: "tool bstep", "data-key": "tool:" + tool.id },
      h("summary", null, st, h("span", { class: "tn" }, label),
        steps.length > 1 ? h("span", { class: "th" }, t("+{n} more step", { n: steps.length - 1 }, "+{n} more steps")) : detail && h("span", { class: "th" }, detail)),
      steps.length > 1 && h("ol", { class: "step-list" }, labels.map(([l, d]) => h("li", null, l, d ? h("span", { class: "muted" }, " " + d) : null))),
      tool.result && h("pre", null, tool.result)),
    src && h("button", { type: "button", class: "step-shot", title: t("Open the screenshot"), onclick: () => openImage(src, shots[shots.length - 1]) },
      h("img", { src, alt: t("Screenshot"), loading: "lazy", onerror: (e) => { e.target.parentElement.remove(); } })));
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast(t("Copied"), { ms: 1200 }); }
  catch (_) { toast(t("Copy failed")); }
}

// the message comes back into the composer (text and attachments) so it can be rewritten; a draft there stays after it
function restoreDraft(r) {
  ui.chat.files = [...(r.files || []).map((f) => ({ name: f.name, path: f.path, preview: null })), ...ui.chat.files];
  renderPendingFiles();
  startChatWith(r.text);
}

async function forkAt(index) {
  if (!ui.chat.id) return;
  try {
    const r = await api("POST", `/api/chats/${ui.chat.id}/fork`, { index });
    ui.chat.list = [r.chat, ...ui.chat.list];
    await openChat(r.chat.id);
    restoreDraft(r);
    toast(t("Forked: edit this message and send it; the original chat stays as it is"));
  } catch (e) { toast(e.message); }
}

async function rewindAt(index) {
  if (!ui.chat.id) return;
  if (ui.chat.running) { toast(t("{agent} is still replying; stop it before rewinding", { agent: agentOf().short })); return; }
  const later = ui.chat.messages.length - index;
  // the messages leave the chat for good (Fork keeps them): a destructive answer, so it looks like one
  const ok = await modal({ title: t("Go back to before this message?"), danger: true,
    ok: later > 1 ? t("Remove {n} messages and rewind", { n: later }) : t("Remove it and rewind"),
    message: t("This message and the {n} after it leave this chat, and {agent} forgets them; the message goes back into the input so you can edit and resend it. Resume data is not rolled back (undo {agent}'s changes in each entry). To keep the original chat, use Fork.", { n: later - 1, agent: agentOf().short }) });
  if (!ok) return;
  try {
    const r = await api("POST", `/api/chats/${ui.chat.id}/rewind`, { index });
    await openChat(ui.chat.id);
    restoreDraft(r);
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- cards: permission / question / plan
function askEl(a) {
  const cached = askEls.get(a.id);
  // the card on screen is kept whole by patchNode (with what the user picked or typed); one built for a redraw stands in for it
  if (cached && cached._status === a.status && !cached.isConnected) return cached;
  const el = a.kind === "question" ? questionCard(a) : a.kind === "plan" ? planCard(a) : permissionCard(a);
  el._status = a.status;
  if (!(cached && cached._status === a.status)) askEls.set(a.id, el);
  return el;
}

async function answerAsk(a, decision, card) {
  for (const b of card.querySelectorAll("button, input, textarea")) b.disabled = true;
  try {
    const r = await api("POST", `/api/chats/${ui.chat.id}/answer`, { request_id: a.id, ...decision });
    Object.assign(a, r.ask);
    updateWaiting(ui.chat.id);
    renderLive(true);
  } catch (e) {
    toast(e.message);
    for (const b of card.querySelectorAll("button, input, textarea")) b.disabled = false;
  }
}

const STATUS_TEXT = { skipped: t("Skipped"), allowed: t("Allowed"), denied: t("Denied"), cancelled: t("Cancelled (the reply was stopped)"), answered: t("Answered"), approved: t("Approved") };
const statusText = (st) => (st === "revise" ? t("Asked {agent} to revise", { agent: agentOf().short }) : STATUS_TEXT[st] || st);

function suggestionLabel(s) {
  if (s.type === "setMode") return MODE_INFO[s.mode] ? t("and switch to “{mode}”", { mode: MODE_INFO[s.mode].label }) : t("and switch mode");
  const where = { session: t("this chat"), localSettings: t("this folder"), projectSettings: t("this project"), userSettings: t("all projects") }[s.destination] || "";
  if (s.type === "addRules" || s.type === "replaceRules") {
    const rules = (s.rules || []).map((r) => r.ruleContent ? `${r.toolName}(${r.ruleContent})` : r.toolName).join(", ");
    return where ? t("don't ask again for {rules} ({where})", { rules, where }) : t("don't ask again for {rules}", { rules });
  }
  if (s.type === "addDirectories") return t("and allow access to {dirs}", { dirs: listOf((s.directories || [])) });
  if (s.type === "session") return t("and don't ask again in this chat");                       // Codex: for this session
  if (s.type === "rule") return t("don't ask again for {rules}", { rules: (s.rules || []).join(" ") });   // Codex: an exec-policy rule
  if (s.type === "option") return s.label;                                                     // an ACP agent's own wording
  return t("and remember");
}

// what a permission card says: all of it (what is long scrolls in its box), since the user allows all of it
const diffSide = (text, cls, mark) => (text ? h("span", { class: cls }, String(text).split("\n").map((l) => mark + l + "\n").join("")) : null);
// whatever else the tool was given, beside what the card already shows
function otherArgs(inp, shown = []) {
  const rest = Object.entries(inp).filter(([k, v]) => !shown.includes(k) && v != null && v !== "");
  return rest.length ? h("pre", { class: "ask-cmd" }, rest.map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v, null, 2)}`).join("\n")) : null;
}
const suggestionRules = (s) => (s.type === "addDirectories" ? s.directories || [] : (s.rules || []).map((r) => (r && typeof r === "object" ? r.ruleContent || r.toolName : r))).join("\n");
function permissionDetail(a) {
  const inp = a.input || {};
  const note = inp.description && h("div", { class: "ask-sub" }, inp.description);
  const path = inp.file_path || inp.notebook_path || inp.path;
  if (/^(Bash|PowerShell)$/.test(a.tool)) {
    return [h("pre", { class: "ask-cmd" }, inp.command || ""), note, otherArgs(inp, ["command", "description"])];
  }
  if (inp.diff !== undefined) {   // Codex: a patch, as a unified diff
    return [h("div", { class: "ask-path" }, path), note,
      h("pre", { class: "ask-diff" }, String(inp.diff || "").split("\n").map((l) => h("span", { class: l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : "" }, l + "\n")))];
  }
  if (a.tool === "Edit" || a.tool === "MultiEdit") {
    const edits = a.tool === "MultiEdit" ? inp.edits || [] : [inp];
    return [h("div", { class: "ask-path" }, path), note,
      edits.length > 1 && h("div", { class: "ask-sub" }, t("{n} edit", { n: edits.length }, "{n} edits")),
      edits.map((e) => [h("pre", { class: "ask-diff" }, diffSide(e.old_string, "del", "− "), diffSide(e.new_string, "add", "+ ")),
        e.replace_all && h("div", { class: "ask-sub" }, t("Replaces every match in the file"))]),
      otherArgs(inp, ["file_path", "notebook_path", "path", "description", "edits", "old_string", "new_string", "replace_all"])];
  }
  if (a.tool === "Write") {
    return [h("div", { class: "ask-path" }, path), note, h("pre", { class: "ask-diff" }, diffSide(inp.content, "add", "+ ")),
      otherArgs(inp, ["file_path", "path", "description", "content"])];
  }
  if (inp.url) return [h("pre", { class: "ask-cmd" }, inp.url), note, otherArgs(inp, ["url", "description"])];
  return [path && h("div", { class: "ask-path" }, path), note, otherArgs(inp, ["description", ["file_path", "notebook_path", "path"].find((k) => inp[k])])];
}

function permissionCard(a) {
  const pending = a.status === "pending";
  const card = h("div", { class: `ask ask-perm ${pending ? "pending" : "done " + a.status}`, "data-ask": a.id });
  card.append(h("div", { class: "ask-h" }, icon("shield"), h("span", { class: "ask-t", title: /^mcp__/.test(a.tool) ? a.tool : null }, t("{agent} wants to {action}", { agent: agentOf().short, action: toolAction(a.tool) })),
    !pending && h("span", { class: "ask-st" }, statusText(a.status))));
  if (pending || a.status !== "cancelled") card.append(h("div", { class: "ask-body" }, permissionDetail(a)));
  if (!pending) return card;
  const reason = h("input", { class: "ask-input", placeholder: t("Tell {agent} what to do instead (optional)", { agent: agentOf().short }), "aria-label": t("Why not") });
  const denyRow = h("div", { class: "ask-row hidden" }, reason, h("button", { type: "button", class: "btn sm", onclick: () => answerAsk(a, { allow: false, message: reason.value }, card) }, t("Deny and send")));
  reason.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); answerAsk(a, { allow: false, message: reason.value }, card); } });
  // the button keeps to two lines (a rule can be the whole command again); a long rule the card doesn't show yet is in it whole
  const labels = (a.suggestions || []).map((s) => t("Allow, {what}", { what: suggestionLabel(s) }));
  const long = (a.suggestions || []).map(suggestionRules).filter((r, i) => labels[i].length > 90 && r && !String((a.input || {}).command || "").includes(r));
  if (long.length) card.querySelector(".ask-body").append(h("div", { class: "ask-sub" }, t("Allowed from then on if you choose not to be asked again:")), h("pre", { class: "ask-cmd" }, long.join("\n")));
  card.append(h("div", { class: "ask-acts" },
    h("button", { type: "button", class: "btn sm primary", onclick: () => answerAsk(a, { allow: true }, card) }, t("Allow")),
    labels.map((label, i) => h("button", { type: "button", class: "btn sm ask-long", "data-wrap": "", title: label.length > 90 ? clipText(label, 600) : null,
      onclick: () => answerAsk(a, { allow: true, suggestion: i }, card) }, h("span", { class: "ask-rule" }, label))),
    h("button", { type: "button", class: "btn sm ghost", onclick: () => answerAsk(a, { allow: false }, card) }, t("Deny")),
    h("button", { type: "button", class: "btn sm ghost", onclick: () => { denyRow.classList.toggle("hidden"); reason.focus(); } }, t("Deny with a reason…"))), denyRow);
  return card;
}

function questionCard(a) {
  const qs = (a.input && a.input.questions) || [];
  const pending = a.status === "pending", status = a.status === "denied" ? "skipped" : a.status;   // a question is never denied, only skipped
  const card = h("div", { class: `ask ask-q ${pending ? "pending" : "done " + status}`, "data-ask": a.id });
  card.append(h("div", { class: "ask-h" }, icon("chat"), h("span", { class: "ask-t" }, qs.length > 1 ? t("{agent} has {n} questions", { agent: agentOf().short, n: qs.length }) : t("{agent} has a question", { agent: agentOf().short })),
    !pending && h("span", { class: "ask-st" }, statusText(status))));
  if (!pending) {
    if (a.answers) card.append(h("div", { class: "ask-body" }, qs.map((q) => h("div", { class: "q-done" }, h("span", { class: "q-q" }, q.question), h("span", { class: "q-a" }, a.answers[q.question] || t("(no answer)"))))));
    return card;
  }
  const picked = qs.map(() => new Set());
  const others = [];
  // never a dead button: with questions unanswered it says how many, and a click takes you to the first of them
  const submit = h("button", { type: "button", class: "btn sm primary", onclick: () => send() }, t("Submit"));
  const left = h("span", { class: "ask-left muted" });
  const missing = () => qs.map((q, i) => i).filter((i) => !(picked[i].size || others[i].value.trim()));
  const valid = () => !missing().length;
  const refresh = () => {
    const n = missing().length;
    left.textContent = n && qs.length > 1 ? t("{n} question left", { n }, "{n} questions left") : "";
    body.querySelectorAll(".q.q-missing").forEach((x, i) => { if (!missing().includes(Number(x.dataset.i))) x.classList.remove("q-missing"); });
  };
  const send = () => {
    const miss = missing();
    if (miss.length) {
      const q = body.querySelector(`.q[data-i="${miss[0]}"]`);
      q.classList.add("q-missing");
      q.scrollIntoView({ block: "nearest" });
      (q.querySelector(".q-opt") || others[miss[0]]).focus();
      return;
    }
    const answers = {};
    qs.forEach((q, i) => { answers[q.question] = [...picked[i], others[i].value.trim()].filter(Boolean).join(", "); });
    answerAsk(a, { answers }, card);
  };
  const body = h("div", { class: "ask-body" });
  qs.forEach((q, i) => {
    const other = h("input", { class: "ask-input", placeholder: t("Other (write your own)"), "aria-label": t("Other answer") });
    others.push(other);
    const opts = (q.options || []).map((o) => {
      const b = h("button", { type: "button", class: "q-opt", "aria-pressed": "false", onclick: () => {
        if (q.multiSelect) { picked[i].has(o.label) ? picked[i].delete(o.label) : picked[i].add(o.label); }
        else { picked[i].clear(); picked[i].add(o.label); other.value = ""; }
        for (const x of b.parentElement.children) x.setAttribute("aria-pressed", String(picked[i].has(x.dataset.label)));
        refresh();
      } }, h("span", { class: "q-l" }, o.label), o.description && h("span", { class: "q-d" }, o.description));
      b.dataset.label = o.label;
      return b;
    });
    other.addEventListener("input", () => {
      if (!q.multiSelect && other.value.trim()) { picked[i].clear(); for (const x of opts) x.setAttribute("aria-pressed", "false"); }
      refresh();
    });
    other.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); send(); } });
    body.append(h("div", { class: "q", "data-i": String(i) }, h("div", { class: "q-head" }, q.header && h("span", { class: "q-tag" }, q.header), h("span", null, q.question),
      q.multiSelect && h("span", { class: "q-multi" }, t("pick any"))), h("div", { class: "q-opts" }, opts), other));
  });
  refresh();
  card.append(body, h("div", { class: "ask-acts" }, submit, left, h("button", { type: "button", class: "btn sm ghost", onclick: () => answerAsk(a, { skip: true }, card) }, t("Skip"))));
  return card;
}

function planCard(a) {
  const pending = a.status === "pending";
  const card = h("div", { class: `ask ask-plan ${pending ? "pending" : "done " + a.status}`, "data-ask": a.id });
  const st = a.status === "approved" ? `${t("Approved")} · ${a.mode === "acceptEdits" ? MODE_INFO.acceptEdits.label : a.mode === "auto" ? MODE_INFO.auto.label : t("Ask before edits")}`
    : statusText(a.status);
  card.append(h("div", { class: "ask-h" }, icon("plan"), h("span", { class: "ask-t" }, t("{agent}'s plan", { agent: agentOf().short })), !pending && h("span", { class: "ask-st" }, st)));
  card.append(h("div", { class: "ask-body md plan-md", html: md((a.input && a.input.plan) || "") }));
  if (a.status === "revise" && a.feedback) card.append(h("div", { class: "ask-body ask-said" }, a.feedback));
  if (!pending) return card;
  const fb = h("textarea", { class: "ask-input", rows: "2", placeholder: t("What should change? e.g. only the wording for now, keep the structure") });
  const fbRow = h("div", { class: "ask-row hidden" }, fb, h("button", { type: "button", class: "btn sm", onclick: () => answerAsk(a, { approve: false, feedback: fb.value }, card) }, t("Send to {agent}", { agent: agentOf().short })));
  card.append(h("div", { class: "ask-acts" },
    h("button", { type: "button", class: "btn sm primary", onclick: () => answerAsk(a, { approve: true, mode: "acceptEdits" }, card) }, t("Approve, accept edits")),
    h("button", { type: "button", class: "btn sm", onclick: () => answerAsk(a, { approve: true, mode: "default" }, card) }, t("Approve, ask before edits")),
    h("button", { type: "button", class: "btn sm ghost", onclick: () => { fbRow.classList.toggle("hidden"); fb.focus(); } }, t("Keep refining…"))), fbRow);
  return card;
}

function updateWaiting(chatId, pending) {
  if (pending === undefined) {
    const live = chatId === ui.chat.id && ui.chat.live ? ui.chat.live.blocks : [];
    pending = live.some((b) => b.type === "ask" && b.status === "pending");
  }
  if (pending) ui.chat.waiting.add(chatId); else ui.chat.waiting.delete(chatId);
  paintChatDot();
  renderChatSelect();
}

// ---------------------------------------------------------------- live updates
let liveFrame = 0;
// The live reply is redrawn on every streamed piece: rows the user opened stay open, and their output keeps its scroll
function keepOpened(from, to) {
  for (const d of from.querySelectorAll("details[data-key]")) {
    const n = to.querySelector(`details[data-key="${CSS.escape(d.dataset.key)}"]`);
    if (!n) continue;
    n.open = d.open;
    const [a, b] = [d.querySelectorAll("pre"), n.querySelectorAll("pre")];
    a.forEach((p, i) => { if (b[i] && p.scrollTop) b[i].scrollTop = p.scrollTop; });
  }
}

function renderLive(now = false) {
  if (liveFrame && !now) return;
  const paint = () => {
    liveFrame = 0;
    const log = $("#chat-log");
    if (!chatShown() || !ui.chat.running || !ui.chat.live) return;
    const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    const el = messageEl({ role: "assistant", blocks: ui.chat.live.blocks, live: true });
    if (ui.chat.liveEl && ui.chat.liveEl.isConnected) { keepOpened(ui.chat.liveEl, el); patchNode(ui.chat.liveEl, el); }
    else { log.append(el); ui.chat.liveEl = el; }
    if (nearBottom) log.scrollTop = log.scrollHeight;
  };
  if (now) { cancelAnimationFrame(liveFrame); paint(); } else liveFrame = requestAnimationFrame(paint);
}

function renderComposerState() {
  const running = !!ui.chat.running;
  if ($("#chat-stop").classList.contains("hidden") === running) { $("#chat-stop").classList.toggle("hidden", !running); fitBar(); }
  const archived = !!(ui.chat.meta && ui.chat.meta.archived);
  paintSend();
  setTip($("#chat-send"), running ? t("Queue: sent after this reply (Enter)") : t("Send (Enter) · Shift+Enter for a new line"));
  $("#chat-input").disabled = !ui.chat.available || archived;
  const parts = [];
  if (ui.subsetId) parts.push(isAll() ? `ALL (${t("All entries")})` : t("the subset “{name}”", { name: subsetName(subset()) }));
  if (ui.sel.kind === "entry" && entryById(ui.sel.id)) parts.push(`“${display(entryById(ui.sel.id).title) || entryLabel(entryById(ui.sel.id))}”`);
  const tool = ui.chat.id ? inToolFolder(ui.chat.meta) && chatPlace(ui.chat.meta) : W.ws === "jobs" && jobsReady() && jobsTool().name;
  const here = screenLine();
  if (W.ws !== "resume") parts.length = 0;   // the resume is not what's on screen there
  if (here) parts.push(here);
  $("#chat-context").textContent = archived ? t("Restore this chat before sending a message.") : tool ? t("This chat runs in {name}'s folder; it can still edit your resume", { name: tool })
    : parts.length ? t("{agent} knows you're looking at: {what}", { agent: agentOf().short, what: parts.join(" · ") }) : "";
  setTip($("#chat-context"), $("#chat-context").textContent);   // whole, where the line is cut
  paintChatDot();
}

// Nothing written: nothing to send. While a reply runs, Stop stands in the send button's place, and what is
// written then can be queued beside it (Stop never goes away while there is something to stop).
function paintSend() {
  const send = $("#chat-send"), stop = $("#chat-stop");
  const empty = !$("#chat-input").value.trim() && !ui.chat.files.length;
  const archived = !!(ui.chat.meta && ui.chat.meta.archived);
  const off = !ui.chat.available || archived || empty, gone = empty && !stop.classList.contains("hidden");
  if (send.disabled !== off) send.disabled = off;
  if (send.classList.contains("hidden") !== gone) { send.classList.toggle("hidden", gone); fitBar(); }
}

function renderTasks() {
  const box = $("#chat-tasks");
  const tasks = (ui.chat.meta && ui.chat.meta.tasks) || [];
  const done = tasks.filter((t) => t.status === "completed").length;
  if (!tasks.length || (done === tasks.length && !ui.chat.running)) { box.classList.add("hidden"); box.replaceChildren(); return; }
  const open = store("tasks-open") !== "0";
  const cur = tasks.find((t) => t.status === "in_progress");
  box.classList.remove("hidden");
  box.replaceChildren(
    h("button", { type: "button", class: "ct-head", "aria-expanded": String(open), onclick: () => { store("tasks-open", open ? "0" : "1"); renderTasks(); } },
      icon("plan"), h("span", { class: "ct-t" }, cur ? cur.active || cur.subject : t("Tasks")), h("span", { class: "ct-n" }, `${done}/${tasks.length}`),
      h("span", { class: "ct-bar" }, h("i", { style: `width:${Math.round((done / tasks.length) * 100)}%` })), icon(open ? "down" : "up")),
    ...(open ? [h("ul", { class: "ct-list" }, tasks.map((t) => h("li", { class: "ct-" + t.status },
      h("span", { class: "ct-ic" }, t.status === "completed" ? icon("check") : t.status === "in_progress" ? h("span", { class: "st running" }) : null),
      h("span", null, t.subject))))] : []));
}

function renderQueue() {
  const box = $("#chat-queue");
  const q = ui.chat.queue || [];
  box.classList.toggle("hidden", !q.length);
  box.replaceChildren(...q.map((item) => h("div", { class: "cq-item" },
    h("span", { class: "cq-tag" }, t("Queued")), h("span", { class: "cq-text" }, item.msg.text || listOf((item.msg.files || []).map((f) => f.name))),
    h("button", { type: "button", class: "btn icon sm ghost", title: t("Edit: takes it back into the message box"), onclick: () => editQueued(item) }, icon("pen")),
    h("button", { type: "button", class: "btn icon sm ghost", title: t("Don't send"), onclick: () => api("DELETE", `/api/chats/${ui.chat.id}/queue/${item.id}`).catch((e) => toast(e.message)) }, icon("x")))));
}
// a queued message back in the box to be changed; one that has just been sent stays sent
async function editQueued(item) {
  const id = ui.chat.id;
  try {
    const r = await api("DELETE", `/api/chats/${id}/queue/${item.id}`);
    if (!r.ok) return;
  } catch (e) { toast(e.message); return; }
  putBack(id, item.msg.text || "", (item.msg.files || []).map((f) => ({ name: f.name, path: f.path, preview: null })));
  $("#chat-input").focus();
}
// ArrowUp in an empty box, as in the agents' own terminals: the queued message to change, or else the last one sent
function recallLast() {
  const q = ui.chat.queue || [];
  if (q.length) { editQueued(q[q.length - 1]); return true; }
  const last = ui.chat.messages.filter((m) => m.role === "user" && m.text && !(m.meta && m.meta.action)).pop();
  if (!last) return false;
  fillBox(last.text, []);
  const input = $("#chat-input");
  input.setSelectionRange(last.text.length, last.text.length);
  return true;
}

// ---------------------------------------------------------------- composer: attachments
function renderPendingFiles() {
  const box = $("#chat-files");
  const files = ui.chat.files;
  keepFiles();
  paintSend();
  box.classList.toggle("hidden", !files.length);
  box.replaceChildren(...files.map((f, i) => h("div", { class: "cf-item" + (f.preview ? " img" : ""), title: f.path || f.name },
    f.preview ? h("img", { src: f.preview, alt: f.name }) : h("span", { class: "cf-ic" }, icon("file")),
    !f.preview && h("span", { class: "cf-name" }, f.name),
    h("button", { type: "button", class: "cf-x", "aria-label": t("Remove {name}", { name: f.name }), onclick: () => { ui.chat.files.splice(i, 1); renderPendingFiles(); } }, icon("x")))));
}

function addBrowserFiles(list) {
  for (const file of list) {
    if (file.size > 30 * 1024 * 1024) { toast(t("{name} is over 30 MB", { name: file.name })); continue; }
    const reader = new FileReader();
    const chat = ui.chat.id;   // where it was added: read a moment later, another chat may be open
    reader.onload = () => {
      const isImg = /^image\/(png|jpeg|gif|webp)$/.test(file.type);
      const files = chat === ui.chat.id || !chat ? ui.chat.files : draftOf(chat).files;
      files.push({ name: file.name || (isImg ? t("pasted image") + ".png" : t("file")), data: reader.result, preview: isImg ? reader.result : null });
      renderPendingFiles();
    };
    reader.readAsDataURL(file);
  }
}

async function pickAttachments() {
  try {
    const r = await api("POST", "/api/pick", { kind: "files", initial: (doc().settings || {}).project_roots?.[0] || null });
    for (const p of r.paths || []) ui.chat.files.push({ name: p.split(/[\\/]/).pop(), path: p, preview: null });
    renderPendingFiles();
    $("#chat-input").focus();
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- composer: slash commands
const slash = { open: false, items: [], active: 0, over: false, mine: false };   // over: opened by its button over a message already written; mine: the button wrote the "/"

function commandList() {
  const cmds = info() ? info().commands : [];
  const local = LOCAL_COMMANDS.map((c) => ({ ...c, local: true }));
  const names = new Set(local.map((c) => c.name));
  return [...local, ...cmds.filter((c) => !names.has(c.name))];
}

function updateSlash() {
  const input = $("#chat-input");
  const m = slash.over ? ["", ""] : input.value.match(/^\/([^\s]*)$/);
  if (!m || (!slash.over && input.selectionStart !== input.value.length)) { closeSlash(); return; }
  const q = m[1].toLowerCase();
  const all = commandList();
  const score = (c) => (c.name.toLowerCase().startsWith(q) || (c.aliases || []).some((a) => a.startsWith(q)) ? 0 : c.name.toLowerCase().includes(q) ? 1 : 2);
  // built-ins and local commands before plugin skills, then shorter names first
  const rank = (c) => score(c) * 10 + (c.local ? 0 : c.name.includes(":") ? 2 : c.source ? 1 : 0);
  slash.items = all.filter((c) => score(c) < 2).sort((a, b) => rank(a) - rank(b) || a.name.length - b.name.length).slice(0, 40);
  slash.active = 0;
  if (!slash.items.length) { closeSlash(); return; }
  const panel = h("div", { class: "slash-menu", id: "slash-menu", role: "listbox", "aria-label": t("Commands and skills") });
  slash.items.forEach((c, i) => panel.append(h("div", { role: "option", id: "slash-opt-" + i, class: "sl-item" + (i === 0 ? " on" : ""), "aria-selected": String(i === 0), "data-i": String(i),
    onpointerdown: (e) => e.preventDefault(), onclick: () => applySlash(i) },
    h("span", { class: "sl-name" }, "/" + c.name, c.hint && h("span", { class: "sl-hint" }, " " + c.hint)),
    h("span", { class: "sl-desc", title: c.desc }, commandDesc(c)),
    h("span", { class: "sl-src" }, c.local ? t("this window") : TERMINAL_ONLY.has(c.name) ? t("terminal only") : c.source === "user" || c.source === "project" ? t("skill") : c.source === "plugin" ? t("plugin") : ""))));
  if (slash.open && Float.cur && Float.cur.panel.classList.contains("slash-menu")) {
    Float.cur.panel.replaceChildren(...panel.childNodes);
    placeFloat(Float.cur);
  } else {
    slash.open = true;
    openFloat(slashAnchor(), panel, { place: "top", align: "start", minWidth: "anchor", onClose: () => {
      slash.open = slash.over = false;
      if (slash.mine && $("#chat-input").value === "/") fillBox("", ui.chat.files);   // the button wrote it, not the user
      slash.mine = false;
      tellSlash();
    } });
  }
  tellSlash();
}
// the list stands on the whole message card, but only the text box and the list's own button belong to it: a press
// on another button of the card does that button's work, in one press
function slashAnchor() {
  const box = $("#composer-box"), btn = $("#chat-slash-btn");
  return { getBoundingClientRect: () => box.getBoundingClientRect(), contains: (n) => btn.contains(n) || $("#chat-input").contains(n),
    closest: (s) => box.closest(s), setAttribute: (k, v) => btn.setAttribute(k, v) };
}
// The button: the same list as typing "/". Over a message already written, that message stays and becomes what the
// command is given.
function openSlash() {
  const input = $("#chat-input");
  input.focus();
  if (!input.value.trim()) { fillBox("/", ui.chat.files); input.setSelectionRange(1, 1); } else slash.over = !/^\/\S*$/.test(input.value);
  slash.mine = !slash.over && input.value === "/";
  updateSlash();
}
// the caret stays in the box: a screen reader learns the row chosen from here
function tellSlash() {
  const input = $("#chat-input");
  if (!slash.open) { input.removeAttribute("aria-activedescendant"); input.removeAttribute("aria-controls"); return; }
  input.setAttribute("aria-controls", "slash-menu");
  input.setAttribute("aria-activedescendant", "slash-opt-" + slash.active);
}
function closeSlash() { if (slash.open && Float.cur && Float.cur.panel.classList.contains("slash-menu")) closeFloat(); slash.open = false; }
function moveSlash(d) {
  const panel = Float.cur && Float.cur.panel;
  if (!panel) return;
  slash.active = (slash.active + d + slash.items.length) % slash.items.length;
  for (const el of panel.querySelectorAll(".sl-item")) { const on = Number(el.dataset.i) === slash.active; el.classList.toggle("on", on); el.setAttribute("aria-selected", String(on)); if (on) el.scrollIntoView({ block: "nearest" }); }
  tellSlash();
}
function applySlash(i = slash.active) {
  const c = slash.items[i];
  if (!c) return;
  const input = $("#chat-input"), written = slash.over ? input.value.trim() : "";
  closeSlash();
  if (written) {   // nothing is sent: the message may not have been meant as this command's words
    if (c.local) { runLocal("/" + c.name); return; }
    fillBox(`/${c.name} ${written}`, ui.chat.files);
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
    return;
  }
  input.value = `/${c.name} `;
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
  keepText();
  if (c.local && !c.hint.startsWith("<")) runLocal(input.value.trim()) && clearInput();
  else if (!c.local && !c.hint && !TERMINAL_ONLY.has(c.name)) submitComposer();   // nothing to fill in: run it, like Claude Code
}
function clearInput() { $("#chat-input").value = ""; keepText(); }

// /model, /effort, /permissions, /clear, /rename are this window's own; true = handled, "keep" = refused, to be corrected
function runLocal(text) {
  const m = text.match(/^\/(\w[\w-]*)(?:\s+(.*))?$/);
  if (!m) return false;
  const [, name, arg = ""] = m;
  const a = arg.trim();
  if (name === "model") {
    if (!a) { openModelMenu(); return true; }
    const hit = allModels().find((x) => x.name.toLowerCase().replace(/\s+/g, "") === a.toLowerCase().replace(/\s+/g, "") || x.value === a);
    if (!hit && !validModelId(a)) { toast(t("Unknown model: {name}", { name: a })); return "keep"; }
    setChatSetting("model", hit ? hit.value : a === "default" ? null : a);
    return true;
  }
  if (name === "effort") {
    if (!a) { openEffortMenu(); return true; }
    const lv = a.toLowerCase(), em = effectiveModel();
    const levels = info() ? em.efforts : Object.keys(EFFORT_INFO);   // the model's own, once they are known
    if (!levels.length) { toast(t("{name} has no effort levels", { name: em.name })); return "keep"; }
    if (lv !== "auto" && !levels.includes(lv)) { toast(t("The effort level can only be {levels}", { levels: [...levels, "auto"].join(" / ") })); return "keep"; }
    setChatSetting("effort", lv === "auto" ? null : lv);
    return true;
  }
  if (name === "permissions" || name === "mode") { openModeMenu(); return true; }
  if (name === "clear" || name === "new") { newChat(); return true; }
  if (name === "rename") {   // before the first message too, as in Claude Code: the chat is made with the name
    if (ui.chat.id) renameChat(a);
    else newChat().then((ok) => ok && renameChat(a));
    return true;
  }
  if (name === "login") { openAgentLogin(); return true; }
  return false;
}

// The chat runs the agent in its machine mode, where `/login` doesn't exist: its own sign-in opens in a terminal
// window of its own (`claude auth login`), and the next message here uses it.
async function openAgentLogin(btn) {
  const a = agentOf();
  if (!a.can_login) { toast((a.login || "").replace(/`/g, "") || t("{tool} has no sign-in command", { tool: a.name }), { ms: 9000 }); return; }
  if (btn) btn.disabled = true;
  try {
    await api("POST", `/api/agents/${encodeURIComponent(a.id)}/login`, {});
    toast(t("A terminal window has opened for signing in to {tool}. After signing in, send the message here again.", { tool: a.name }), { ms: 9000 });
  } catch (e) { toast(e.message, { ms: 9000 }); }
  if (btn) btn.disabled = false;
}

// ---------------------------------------------------------------- sending
// A button that asks the AI starts a chat of its own (Settings can turn this off): a long chat sends its whole
// history again with every message, and once the agent's cache has expired all of it counts against the plan.
// The open chat is used as it is while nothing has been said in it yet.
function aiNewChat() { return !(S && S.claude && S.claude.ai_new_chat === false); }
async function freshChatForButton() {
  if (!ui.chat.id) return;
  if (!(ui.chat.meta || {}).archived && (!aiNewChat() || !(ui.chat.messages.length || ui.chat.running))) return;   // an archived chat takes no message
  const c = await createChat();
  await openChat(c.id);
}

// the chat's name on screen before the server's answer (its first message names it there too: core/chat.py)
function nameChatHere(title) {
  const name = title.split(/\s+/).join(" ").trim().slice(0, 60);
  const now = (ui.chat.meta || {}).title;
  if (!name || !ui.chat.meta || (now && !["New chat", "新对话", t("New chat")].includes(now))) return;   // renamed by the user: theirs
  ui.chat.meta = { ...ui.chat.meta, title: name };
  ui.chat.list = ui.chat.list.map((c) => (c.id === ui.chat.id ? { ...c, title: name } : c));
  renderChatSelect();
}

async function startChatWith(text, { fresh = false, title = "" } = {}) {
  if (fresh) { try { await freshChatForButton(); } catch (e) { toast(e.message); return; } }
  ui.chat.nextTitle = title ? { chat: ui.chat.id, title } : null;   // no chat yet (null): the one sendChat makes
  showChat();
  const ta = $("#chat-input");
  // a draft already in the box stays, after the text; the same button pressed again changes nothing
  const own = ta.value, again = own.startsWith(text.trim());
  if (!again) ta.value = bothTexts(text, own);
  keepText();
  ta.focus();
  const at = again || !own.trim() ? ta.value.length : text.trimEnd().length;
  ta.setSelectionRange(at, at);
}

// fresh: sent by a button (not typed in the chat), so it goes to a new chat when Settings says so (aiNewChat)
// title: the chat's name if this is its first message, for a button's chat (user, 2026-11-08: "星河科技 添加", not the
// first 28 characters of its prompt); the server names an editor action's chat itself (resume/api.py chat_title)
// shown: what the chat shows of a message the window sends by itself, when the agent is told more (aiCheck)
// to: {chat}, filled with the chat it goes to; typed: from the box, where it returns when it did not go
const sending = { key: "", preparing: false, done: null };
async function sendChat(text, opts = {}) {
  const key = [text, opts.action || "", opts.entryId || "", (opts.files || []).length].join("\u0000");
  // one at a time, so they reach the chat in the order sent. The same one again before the first shows (a double
  // click on a suggestion) is meant once: with no chat yet it made two, each with a reply of its own
  while (sending.done) {
    if (sending.preparing && sending.key === key) return false;
    await sending.done;
  }
  let over;
  Object.assign(sending, { key, preparing: true, done: new Promise((r) => { over = r; }) });
  try { return await deliverChat(text, opts); }
  finally { sending.done = null; sending.preparing = false; over(); }
}
const posting = new Set(), stopAsked = new Set();   // chats whose message the server has not taken yet; ... and Stop was pressed meanwhile
async function stopChat() {
  const id = ui.chat.id;
  if (!id) return;
  if (posting.has(id)) stopAsked.add(id);   // nothing runs there yet: stopped once it does (deliverChat)
  try { await api("POST", `/api/chats/${id}/cancel`); } catch (e) { toast(e.message); }
}
async function deliverChat(text, { action = null, entryId = null, target = null, lang = null, path = null, files = [], fresh = false, title = "", all = false, interviewId = null, extra = null, shown = "", typed = false, to = {} } = {}) {
  if (!ui.chat.available) { toast(t("The {cmd} command was not found", { cmd: agentOf().exe })); return false; }
  if (!action && !text.trim() && !files.length) return false;
  try {
    if (fresh) await freshChatForButton();
    to.chat = ui.chat.id;
    if (action && ui.chat.running) { toast(t("{agent} is still replying; wait or stop it first", { agent: agentOf().short })); return false; }
    await saveDraft();
    if (!to.chat) {
      const c = await createChat();
      to.chat = c.id;
      if (!ui.chat.id) {
        setChatId(c.id); ui.chat.meta = c; ui.chat.messages = [];
        store(chatKey(), c.id);
        renderChatSelect();
      }
    }
  } catch (e) { toast(e.message); return false; }
  const cid = to.chat, here = () => ui.chat.id === cid;   // the user may open another chat while it is on its way
  if (here()) showChat();
  const batch = action && action.startsWith("batch_");
  const attachments = files.map((f) => (f.data ? { name: f.name, data: f.data } : { name: f.name, path: f.path }));
  const editing = W.ws === "resume" && ui.sel.kind === "entry" ? ui.sel.id : null;   // elsewhere the resume isn't on screen
  // a button that only filled the composer (startChatWith) named the chat the user sends it in
  const next = ui.chat.nextTitle;
  const named = title || (next && (next.chat === cid || next.chat === null) ? next.title : "");   // null: no chat then
  ui.chat.nextTitle = null;
  const body = { text, subset_id: ui.subsetId, entry_id: batch ? null : entryId || editing, action, target, lang, path, attachments, screen: screenLine(), ws: W.ws, title: named, all, interview_id: interviewId, shown: shown || undefined, ...(extra || {}) };
  const queued = here() ? ui.chat.running : (ui.chat.busy || []).includes(cid);
  if (here()) ui.chat.messages = ui.chat.messages.filter((m) => !m.unsent);   // an earlier try that never reached the server
  if (named && here() && !queued && !ui.chat.messages.length) nameChatHere(named);   // shown at once; the server keeps the same
  let mine = null;
  if (!queued && here()) {
    ui.chat.running = true;
    ui.chat.live = { blocks: [], started_at: Date.now() / 1000 };
    ui.chat.thinking = 0;
    const who = entryId ? `“${display((entryById(entryId) || {}).title) || entryLabel(entryById(entryId))}”` : "";
    mine = { role: "user", at: Date.now() / 1000, text: action ? `${who}${text ? ": " + text : ""}` || "…" : shown || text, meta: { action },
      files: files.map((f) => ({ name: f.name, path: f.path || "", image: !!f.preview, preview: f.preview })) };
    ui.chat.messages.push(mine);
    renderChat();
    renderComposerState();
  }
  sending.preparing = false;
  if (!queued) posting.add(cid);
  try {
    const r = await api("POST", `/api/chats/${cid}/send`, body);
    posting.delete(cid);
    if (stopAsked.delete(cid)) api("POST", `/api/chats/${cid}/cancel`).catch((e) => toast(e.message));
    if (here() && (queued || r.queued || !mine)) { reloadChat(); return true; }   // queued, or the last reply ended meanwhile: take the server's view
    // the message as the server took it; the chat may have been fetched anew meanwhile (chatCatchUp), with its own copy
    if (mine) { mine.text = r.shown ?? (shown || text); mine.files = r.files || []; }
    api("GET", "/api/chats").then((l) => { ui.chat.list = l.chats; renderChatSelect(); }).catch(() => {});   // the new title
    return true;
  } catch (e) {
    posting.delete(cid);
    stopAsked.delete(cid);
    if (!here()) {   // said with the chat's name: its error used to land in whichever chat was open
      const c = ui.chat.list.find((x) => x.id === cid);
      toast(t("The message in “{chat}” was not sent: {error}", { chat: (c && c.title) || t("New chat"), error: e.message }), { ms: 8000 });
      return false;
    }
    if (!mine) { toast(e.message); return false; }
    ui.chat.running = false;
    ui.chat.live = null;
    // never reached the server: what was typed goes back to the box, a button's stays until the next try
    ui.chat.messages = ui.chat.messages.filter((m) => m !== mine);
    if (!typed) ui.chat.messages.push({ ...mine, unsent: true });
    ui.chat.messages.push({ role: "assistant", blocks: [], error: e.message, unsent: true });
    renderChat();
    renderComposerState();
    return false;
  }
}

// a button's AI work (ui.js AI_WORK): spinning from the click until the chat it started stops replying. `start`
// sends the chat (sendChat's true, or jobChat's reply); one that didn't start, or ended already, stops at once.
// `check`, when given, looks at the data once the chat ends and says whether the work is really there
// (docs/AI_BUTTON_CHECKS.md): async () => ({ ok, say, again }) or null when it can't tell.
async function aiRun(key, start, check = null) {
  if (AI_WORK.has(key)) return null;
  AI_WORK.set(key, { chat: null, check });
  paintAiWorking();
  let r = null;
  try { r = await start(); } catch (e) { toast(e.message); }
  const chat = r && r.chat ? r.chat.id : r ? ui.chat.id : null;
  if (!chat) { AI_WORK.delete(key); paintAiWorking(); return r; }
  AI_WORK.get(key).chat = chat;
  if (!["running", "waiting"].includes(chatState(chat))) {   // a quick reply ended while the request was out
    const last = chat === ui.chat.id ? ui.chat.messages[ui.chat.messages.length - 1] : null;
    aiRunDone(chat, last && last.error, !!(last && last.cancelled));
  }
  return r;
}

// a chat stopped replying: its buttons stop spinning, and with the chat out of sight a toast says it is done.
// One the user stopped is over: no check, nothing sent back by itself (user, 2026-11-30: a stopped chat was
// sent "not done yet, so Claude goes on" twice; the server says cancelled but not error).
function aiRunDone(chatId, error, cancelled = false) {
  const done = [...AI_WORK].filter(([, w]) => w.chat === chatId);
  if (!done.length) return;
  if (cancelled) {
    done.forEach(([k]) => { AI_WORK.delete(k); aiAgain.delete(k); });
    paintAiWorking();
    return;
  }
  const checks = done.filter(([, w]) => w.check);
  // checked work keeps spinning until it is judged: a check may wait for a scan to end first
  done.forEach(([k, w]) => (!error && w.check ? (w.chat = null) : AI_WORK.delete(k)));
  paintAiWorking();
  if (!error && checks.length) { aiCheck(chatId, checks); return; }
  if (!error && (!chatShown() || document.hidden || chatId !== ui.chat.id))
    toast(t("{agent} is done; see the chat", { agent: agentShortOf(chatId) }), { ms: 6000, action: { label: t("Show me"), fn: async () => { if (chatId !== ui.chat.id) await openChat(chatId); showChat(); } } });
}

// the chat ended: what it was asked to do is looked for in the data, never taken on its word. Done says what
// was done; not done is sent back to the AI by itself, in the same chat with what is missing, up to AI_AGAIN times
// ("AI老是不负责任地撂挑子", user, 2026-11-09: 小米's chat ended with 10 of its 783 roles); after that the window says
// what is missing and offers to ask again, checked the same way.
const AI_AGAIN = 2;
const aiAgain = new Map();   // button's key -> times sent back by itself
async function aiCheck(chatId, checks) {
  const results = [];
  for (const [key, w] of checks) {
    let r = null;
    try { r = await w.check(); } catch (e) { r = null; }
    if (r) results.push({ key, check: w.check, ...r });
  }
  checks.forEach(([key, w]) => { if (AI_WORK.get(key) === w) AI_WORK.delete(key); });
  paintAiWorking();
  if (!results.length) return;
  const miss = results.find((r) => !r.ok);
  if (!miss) { results.forEach((r) => aiAgain.delete(r.key)); toast(results.map((r) => r.say).join(" · "), { ms: 6000 }); return; }
  const sent = aiAgain.get(miss.key) || 0;
  if (miss.again && sent < AI_AGAIN) {
    aiAgain.set(miss.key, sent + 1);
    toast(t("Not done yet, so {agent} goes on: {missing}", { agent: agentShortOf(chatId), missing: miss.say }), { ms: 8000 });
    const text = miss.again + " " + t("Don't stop until it is done, or until you have shown it can't be: each way you tried, the exact request and what came back.");
    // the chat shows what was found (`shown`, when the check gives one), not the instruction to the agent
    const shown = miss.shown || "";
    // in its own chat, never switching the one the user has open
    aiRun(miss.key, () => chatId === ui.chat.id ? sendChat(text, { shown })
      : api("POST", `/api/chats/${chatId}/send`, { text, shown: shown || undefined, subset_id: ui.subsetId, screen: screenLine(), ws: W.ws }).then(() => ({ chat: { id: chatId } })), miss.check);
    return;
  }
  aiAgain.delete(miss.key);
  toast(miss.say, { ms: 15000, warn: true, action: miss.again && { label: t("Ask again"), fn: async () => {
    if (chatId !== ui.chat.id) await openChat(chatId);
    showChat();
    aiRun(miss.key, () => sendChat(miss.again, { shown: miss.shown || "" }), miss.check);
  } } });
}

async function submitComposer() {
  const own = $("#chat-input").value, text = own.trim(), files = ui.chat.files;
  if (!text && !files.length) return;
  const local = !files.length && runLocal(text);
  if (local) { if (local !== "keep") clearInput(); return; }
  // emptied at once, so what is typed while it is on its way is a message of its own; it comes back if it did not go
  const to = { chat: ui.chat.id };
  fillBox("", []);
  if (!(await sendChat(text, { files, typed: true, to }))) putBack(to.chat, own, files);
}

// a reply ended or waits for the user while they are in another app: the window's taskbar button flashes
function askAttention() {
  if (!document.hasFocus()) api("POST", "/api/attention").catch(() => {});
}

// ---------------------------------------------------------------- server events
async function onChatEvent(type, ev) {
  ui.chatEvents = (ui.chatEvents || 0) + 1;   // how many came (a failed test reports it: tests/conftest.py)
  if (ev && ev.chat === ui.chat.id) ui.chat.evCount = (ui.chat.evCount || 0) + 1;   // openChat: newer than a fetch on its way
  if (type === "claude.info") { if (!ev.agent || ev.agent === chatAgentId()) loadClaudeInfo(); else if (ui.agentInfo) delete ui.agentInfo[ev.agent]; return; }
  if (type === "claude.limits") { if (!ev.agent || ev.agent === chatAgentId()) { ui.claude = { ...ui.claude, limits: ev }; renderContextRing(); } return; }
  if (type === "chat.start") {
    if (ev.chat === ui.chat.id && ui.chat.live && ev.started_at) ui.chat.live.started_at = ev.started_at;
    paintChatDot([...new Set([...(ui.chat.busy || []), ev.chat])]);
    // a reply this page did not start (another window, or one that began as the last ended): catch up
    if (ev.chat === ui.chat.id && !ui.chat.running) { ui.chat.running = true; ui.chat.live = { blocks: [], started_at: ev.started_at || Date.now() / 1000 }; renderComposerState(); reloadChat(); }
    return;
  }
  if (type === "chat.ask") {
    if (ev.chat === ui.chat.id && !ui.chat.running) { reloadChat(); return; }
    const here = ev.chat === ui.chat.id && ui.chat.running;
    if (here) {
      const live = ui.chat.live || (ui.chat.live = { blocks: [] });
      const i = live.blocks.findIndex((x) => x.type === "ask" && x.id === ev.ask.id);
      if (i >= 0) Object.assign(live.blocks[i], ev.ask); else live.blocks.push(ev.ask);
      renderLive(true);
    }
    updateWaiting(ev.chat, here ? undefined : ev.ask.status === "pending");
    if (ev.ask.status === "pending") askAttention();
    if (ev.ask.status === "pending" && (ev.chat !== ui.chat.id || !chatShown() || document.hidden)) {
      const agent = agentShortOf(ev.chat);
      const what = ev.ask.kind === "question" ? t("{agent} has a question", { agent }) : ev.ask.kind === "plan" ? t("{agent}'s plan is waiting for your approval", { agent }) : t("{agent} wants to {action}", { agent, action: toolAction(ev.ask.tool) });
      toast(what, { ms: 8000, action: { label: t("Show me"), fn: async () => { if (ev.chat !== ui.chat.id) await openChat(ev.chat); showChat(); } } });
    }
    return;
  }
  if (type === "chat.unsent") {   // queued behind a reply that was stopped or died
    putBack(ev.chat, ev.messages.map((m) => m.text).filter(Boolean).join("\n\n"),
      ev.messages.flatMap((m) => m.files || []).map((f) => ({ name: f.name, path: f.path, preview: null })));
    if (ev.chat === ui.chat.id) toast(t("The queued messages were not sent; they are back in the message box"), { ms: 5000 });
    return;
  }
  if (type === "chat.title") {   // the agent named a chat the user started by typing (core/naming.py)
    ui.chat.list = ui.chat.list.map((c) => (c.id === ev.chat ? { ...c, title: ev.title } : c));
    if (ev.chat === ui.chat.id && ui.chat.meta) ui.chat.meta = { ...ui.chat.meta, title: ev.title };
    renderChatSelect();
    return;
  }
  if (type === "chat.done" && ev.chat !== ui.chat.id) setUnread(ev.chat, true);   // ended while the user was elsewhere
  if (type === "chat.done") { paintChatDot((ui.chat.busy || []).filter((id) => id !== ev.chat)); aiRunDone(ev.chat, ev.error, ev.cancelled); askAttention(); }
  if (ev.chat !== ui.chat.id) {
    if (type === "chat.done") {
      const r = await api("GET", "/api/chats");
      ui.chat.list = r.chats;
      ui.chat.waiting = new Set(r.waiting || []);
      renderChatSelect();
      paintChatDot(r.running);
    }
    return;
  }
  const live = ui.chat.live || (ui.chat.live = { blocks: [] });
  if (type === "chat.init") {
    if (ui.chat.meta) { ui.chat.meta.model = ev.model; ui.chat.meta.mode_actual = ev.mode; }
    renderPickers();
  } else if (type === "chat.context") {
    if (ui.chat.meta) ui.chat.meta.context = ev.context;
    renderContextRing(); if (CX.paint) CX.paint();
  } else if (type === "chat.meta") {
    ui.chat.meta = ev.meta; renderPickers();
  } else if (type === "chat.status") {
    live.status = ev.text || ""; live.status_kind = ev.kind || ""; live.status_data = ev.data || {};
    const shown = document.querySelectorAll(".working");
    if (shown.length) shown.forEach(paintWorking); else renderLive();
  } else if (type === "chat.thinking") {
    ui.chat.thinking = ev.tokens; if (!live.blocks.length) renderLive();
  } else if (type === "chat.delta") {
    const kind = ev.kind || "text";
    const last = live.blocks[live.blocks.length - 1];
    if (last && last.type === kind) last.text += ev.text; else live.blocks.push({ type: kind, text: ev.text });
    renderLive();
  } else if (type === "chat.tool" || type === "chat.block") {
    const b = ev.tool || ev.block;
    const i = b.id ? live.blocks.findIndex((x) => x.id === b.id && x.type === b.type) : -1;
    if (i >= 0) live.blocks[i] = b; else live.blocks.push(b);
    renderLive();
  } else if (type === "chat.tasks") {
    if (ui.chat.meta) ui.chat.meta.tasks = ev.tasks; renderTasks();
  } else if (type === "chat.queue") {
    ui.chat.queue = ev.queue; renderQueue();
  } else if (type === "chat.reply" || type === "chat.next") {
    if (type === "chat.next" && ui.chat.live) {
      ui.chat.live.started_at = ev.started_at || Date.now() / 1000;
      ui.chat.thinking = 0;
    }
    reloadChat();
  } else if (type === "chat.done") {
    ui.chat.running = false;
    ui.chat.thinking = 0;
    updateWaiting(ev.chat, false);
    await openChat(ui.chat.id, { quiet: !chatShown(), refresh: true });
    const r = await api("GET", "/api/chats");
    ui.chat.list = r.chats;
    renderChatSelect();
    renderComposerState();
    await refresh();
    finishAi(ev.chat);
    if (ev.error && !chatShown()) toast(isLoginError(ev.error) ? t("{tool} isn't signed in; see the chat", { tool: agentOf().name }) : t("{agent} ran into an error; see the chat", { agent: agentOf().short }));
  }
}

const CHAT_EVENTS = ["chat.start", "chat.init", "chat.context", "chat.meta", "chat.title", "chat.thinking", "chat.delta", "chat.tool", "chat.block", "chat.ask",
  "chat.tasks", "chat.queue", "chat.reply", "chat.next", "chat.done", "chat.status", "chat.unsent", "claude.info", "claude.limits"];
function listenChat(es) {
  for (const name of CHAT_EVENTS) es.addEventListener(name, (m) => onChatEvent(name, JSON.parse(m.data)));
}

// ---------------------------------------------------------------- wiring
// Select text in the chat and a "Quote" button appears by it, as in the Claude app: it puts the text in the
// box as a quote ("> …") to reply to, after anything already typed
let quoteBtn = null;
function quoteSelection() {
  const sel = getSelection();
  const log = $("#chat-log");
  const text = sel && !sel.isCollapsed ? sel.toString().trim() : "";
  if (!text || !log.contains(sel.anchorNode) || !log.contains(sel.focusNode) || $("#chat-input").disabled) { hideQuote(); return; }
  const r = sel.getRangeAt(0).getBoundingClientRect(), box = log.getBoundingClientRect();
  if (!quoteBtn) {
    quoteBtn = h("button", { type: "button", class: "btn sm chat-quote from-chat", onpointerdown: (e) => e.preventDefault(), onclick: () => quoteInto(quoteBtn.dataset.text) },
      icon("quote"), t("Quote"));
    document.body.append(quoteBtn);
  }
  quoteBtn.dataset.text = text;
  quoteBtn.classList.remove("hidden");
  const w = quoteBtn.offsetWidth, hgt = quoteBtn.offsetHeight;
  const above = r.top - hgt - 6 >= box.top;   // above the selection, or below it at the top of the log
  quoteBtn.style.left = Math.round(Math.min(Math.max(r.left + r.width / 2 - w / 2, box.left + 4), box.right - w - 4)) + "px";
  quoteBtn.style.top = Math.round(above ? r.top - hgt - 6 : Math.min(r.bottom + 6, box.bottom - hgt - 4)) + "px";
}
function hideQuote() { if (quoteBtn) quoteBtn.classList.add("hidden"); }
function quoteInto(text) {
  const ta = $("#chat-input");
  const quote = text.split("\n").map((l) => (l.trim() ? "> " + l : ">")).join("\n") + "\n\n";
  const before = ta.value.replace(/\s+$/, "");
  ta.value = (before ? before + "\n\n" : "") + quote;
  getSelection().removeAllRanges();
  hideQuote();
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
  ta.dispatchEvent(new Event("input", { bubbles: true }));
}

function wireChat() {
  ui.w.chat = uiSelect({ id: "chat-select", cls: "grow", label: t("Chats"), placeholder: t("No chats yet"), within: ".pane.left", marks: true, onChange: (id) => openChat(id),
    // a longer list is searched, by the chats' names and by what was said in them
    search: (list) => list.length > 6, searchPlaceholder: t("Search chats"), searchMoreMin: 2,
    searchMore: async (q) => (await api("GET", "/api/chats/search?q=" + encodeURIComponent(q))).found });
  $("#chat-select-slot").replaceWith(ui.w.chat.el);
  $("#chat-new").append(icon("plus"));
  $("#chat-more").append(icon("more"));
  $("#chat-slash-btn").append(icon("slash"));
  $("#chat-end").append(icon("toEnd"));
  $("#chat-send").append(icon("send"));
  $("#chat-stop").append(icon("stop"));
  $("#chat-attach").append(icon("clip"));
  $("#chat-new").onclick = () => newChat();
  $("#chat-more").onclick = (e) => openChatMenu(e.currentTarget);
  // the text box keeps the focus: the button is a second way to type "/"
  $("#chat-slash-btn").addEventListener("pointerdown", (e) => e.preventDefault());
  $("#chat-slash-btn").onclick = openSlash;
  $("#chat-attach").onclick = pickAttachments;
  $("#chat-model-btn").onclick = (e) => (Float.cur && Float.cur.anchor === e.currentTarget ? closeFloat() : openModelMenu(e.currentTarget));
  $("#chat-agent-btn").onclick = (e) => (Float.cur && Float.cur.anchor === e.currentTarget ? closeFloat() : openAgentMenu(e.currentTarget));
  $("#chat-mode-btn").onclick = (e) => (Float.cur && Float.cur.anchor === e.currentTarget ? closeFloat() : openModeMenu(e.currentTarget));
  $("#chat-ctx-btn").onclick = (e) => (Float.cur && Float.cur.anchor === e.currentTarget ? closeFloat() : openContextPanel(e.currentTarget));
  $("#chat-send").onclick = submitComposer;
  $("#chat-stop").onclick = stopChat;
  const input = $("#chat-input");
  input.setAttribute("aria-label", t("Message"));
  input.setAttribute("aria-autocomplete", "list");
  const kept = draftOf(NO_CHAT);
  fillBox(kept.text, kept.files);
  input.addEventListener("input", keepText);
  input.addEventListener("input", () => { slash.over = false; updateSlash(); });
  // the whole card is the message box: a press between its buttons puts the caret in the text
  $("#composer-box").addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || input.disabled || e.target.closest("button, textarea, .cf-item")) return;
    e.preventDefault();
    input.focus();
  });
  new ResizeObserver(fitBar).observe($("#composer-bar"));
  // the log at its end stays at its end when its height changes: a longer message being typed, the task list, a file
  // added. It hid the last lines, and a card's buttons, behind the box
  const log = $("#chat-log");
  let tall = log.clientHeight;
  // reading further up, a way back to the end
  const paintEnd = () => $("#chat-end").classList.toggle("hidden", log.scrollHeight - log.scrollTop - log.clientHeight < 240);
  log.addEventListener("scroll", paintEnd, { passive: true });
  $("#chat-end").onclick = () => { log.scrollTop = log.scrollHeight; input.focus({ preventScroll: true }); };
  new ResizeObserver(() => {
    const now = log.clientHeight;
    if (now && tall && now !== tall && log.scrollHeight - log.scrollTop - tall < 40) log.scrollTop = log.scrollHeight;
    if (now) tall = now;
    paintEnd();
  }).observe(log);
  // "just now" doesn't stay just now while the chat is open
  setInterval(() => { if (!document.hidden) paintTimes(); }, 30e3);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) paintTimes(); });
  // Escape puts a chat that floats over the work away, unless a menu or a dialog of its own takes the key first
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || e.isComposing || Float.cur || $("#modal-root").firstChild || !chatFloats() || !chatShown()) return;
    if (e.target !== document.body && !$("#chat").contains(e.target)) return;
    e.preventDefault();
    e.stopPropagation();
    setChatPane(false);
    $("#chat-toggle").focus();
  }, true);
  // a file let go beside the chat: the browser would open it in place of the app
  for (const type of ["dragover", "drop"]) document.addEventListener(type, (e) => {
    if (e.defaultPrevented || !e.dataTransfer || ![...e.dataTransfer.types].includes("Files")) return;
    e.preventDefault();
    if (type === "dragover") e.dataTransfer.dropEffect = "none";
  });
  document.addEventListener("selectionchange", () => requestAnimationFrame(quoteSelection));
  $("#chat-log").addEventListener("scroll", hideQuote, { passive: true });
  input.addEventListener("keydown", (e) => {
    if (slash.open) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); moveSlash(e.key === "ArrowDown" ? 1 : -1); return; }
      if ((e.key === "Enter" && !e.isComposing) || e.key === "Tab") { e.preventDefault(); applySlash(); return; }
    }
    if (e.key === "Tab" && e.shiftKey) { e.preventDefault(); cycleMode(); return; }
    if (e.key === "Escape" && !e.isComposing && !Float.cur && ui.chat.running) { e.preventDefault(); stopChat(); return; }
    if (e.key === "ArrowUp" && !e.isComposing && !e.shiftKey && !input.value && !ui.chat.files.length && recallLast()) { e.preventDefault(); return; }
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submitComposer(); }
  });
  input.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData && e.clipboardData.files) || []];
    if (files.length) { e.preventDefault(); addBrowserFiles(files); }
  });
  const pane = $("#chat");
  pane.addEventListener("dragover", (e) => { if ([...e.dataTransfer.types].includes("Files")) { e.preventDefault(); pane.classList.add("drop"); } });
  pane.addEventListener("dragleave", (e) => { if (!pane.contains(e.relatedTarget)) pane.classList.remove("drop"); });
  pane.addEventListener("drop", (e) => {
    pane.classList.remove("drop");
    if (!e.dataTransfer.files.length) return;
    e.preventDefault();
    addBrowserFiles([...e.dataTransfer.files]);
    input.focus();
  });
  renderPickers();
}
