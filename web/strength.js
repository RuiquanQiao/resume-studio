// What a company is in and how strong it is, as data (jobhunt/strength.py, 2026-12-22): its industries, picked from one
// shared list, and the points its strength is judged by, each its own value with its date and source. Used by the
// companies table, a company's page and the employer directory. Loaded before hunt.js: only definitions.
"use strict";

const STR = () => (H.data && H.data.strengths) || { industries: [], standing: [] };
const industryName = (id) => (STR().industries.find((x) => x.id === id) || { name: id }).name;
const standingName = (id) => (STR().standing.find((x) => x.id === id) || { name: id }).name;
const industryChips = (ids) => h("div", { class: "ind-chips" }, (ids || []).map((id) => h("span", { class: "state-chip s-plain" }, industryName(id))));

const MONEY_POINTS = ["cap", "valuation", "revenue", "profit", "assets"];
const POINT_NAMES = { listed: "Listing status", ticker: "Exchange and code", cap: "Market value", valuation: "Valuation", funding: "Funding",
  employees: "Employees", revenue: "Revenue", profit: "Net profit", assets: "Total assets", founded: "Founded", standing: "Standing", growth: "Revenue growth" };
const CURRENCY_ZH = { CNY: "元", USD: "美元", HKD: "港元", EUR: "欧元", GBP: "英镑", JPY: "日元", AUD: "澳元", SGD: "新加坡元", KRW: "韩元", CHF: "瑞士法郎", TWD: "新台币", CAD: "加元" };
// What one unit is worth in US dollars, roughly, as of 2026-12: only to put figures in different currencies in order,
// never shown. (campus-employers' docs/index.html sorts by the same idea.) A currency not here sorts last.
const USD_ROUGHLY = { USD: 1, CNY: 0.14, HKD: 0.128, EUR: 1.15, GBP: 1.33, JPY: 0.0065, AUD: 0.66, SGD: 0.77, KRW: 0.0007, CHF: 1.25, TWD: 0.032, CAD: 0.72,
  NZD: 0.58, INR: 0.0115, SEK: 0.105, NOK: 0.098, DKK: 0.154, MYR: 0.24, THB: 0.031, IDR: 0.00006, PHP: 0.017, VND: 0.000038, MOP: 0.124, AED: 0.272,
  SAR: 0.267, ILS: 0.3, TRY: 0.024, ZAR: 0.057, BRL: 0.185, MXN: 0.054, PLN: 0.27, CZK: 0.047 };
const usdRoughly = (v) => (v && USD_ROUGHLY[v.currency] ? v.value * USD_ROUGHLY[v.currency] : null);
const strZh = () => I18N.lang.startsWith("zh");

// 423701834000 → 4,237 亿 / 423.7 billion
function amountText(n) {
  const a = Math.abs(n);
  const units = strZh() ? [[1e12, "万亿"], [1e8, "亿"], [1e4, "万"]] : [[1e12, t("trillion")], [1e9, t("billion")], [1e6, t("million")]];
  for (const [size, unit] of units) {
    if (a >= size) {
      const x = n / size;
      return (Math.abs(x) >= 1000 ? Math.round(x) : Number(x.toPrecision(4))).toLocaleString("en-US") + " " + unit;
    }
  }
  return n.toLocaleString("en-US");
}
function moneyText(v) {
  if (!v) return "";
  if (strZh()) return CURRENCY_ZH[v.currency] ? amountText(v.value) + CURRENCY_ZH[v.currency] : v.currency + " " + amountText(v.value);
  return v.currency + " " + amountText(v.value);
}
// what was typed → a number: 4237亿, 1,200 万, 423.7 billion, 3.2bn, 185839; null when it isn't one
function parseAmount(s) {
  const m = String(s || "").replace(/[,，\s]/g, "").match(/^([-−]?\d+(?:\.\d+)?)(万亿|亿|万|千|trillion|tn|t|billion|bn|b|million|mn|m|thousand|k)?(?:元|人)?$/i);
  if (!m) return null;
  const by = { 万亿: 1e12, 亿: 1e8, 万: 1e4, 千: 1e3, trillion: 1e12, tn: 1e12, t: 1e12, billion: 1e9, bn: 1e9, b: 1e9, million: 1e6, mn: 1e6, m: 1e6, thousand: 1e3, k: 1e3 };
  return Math.round(Number(m[1].replace("−", "-")) * (m[2] ? by[m[2].toLowerCase()] || 1 : 1));
}
const growthText = (g) => (g > 0 ? "+" : "") + g + "%";
// how its revenue is going, by rule from the last full year's growth, so it changes with the figures and nobody has to
// judge or remember it (user, 2026-12-23: "上升期" written once is out of date the next year)
function trendText(f) {
  if (f.growth == null) return "";
  const word = f.growth >= 20 ? t("Growing fast") : f.growth >= 5 ? t("Growing steadily") : f.growth > -5 ? t("About level") : t("Declining");
  return word + " " + growthText(f.growth) + (f.profit && f.profit.value < 0 ? (strZh() ? "，" : ", ") + t("loss-making") : "");
}
const listedText = (f) => (f.listed === "yes" ? t("Listed") : f.listed === "no" ? t("Not listed") : "");

// a point's value in words, "" when it has none
function pointText(f, k) {
  if (k === "listed") return listedText(f);
  if (k === "employees") return f.employees ? t("{n} people", { n: f.employees.value.toLocaleString("en-US") }) : "";
  if (MONEY_POINTS.includes(k)) return moneyText(f[k]);
  if (k === "standing") return (f.standing || []).map(standingName).join(strZh() ? "、" : ", ");
  if (k === "growth") return f.growth == null ? "" : growthText(f.growth);
  return f[k] == null ? "" : String(f[k]);
}
// the few points a list row shows, the most telling first: [label, value]
function strengthLines(f, max = 4) {
  const out = [];
  const add = (k, v = pointText(f, k)) => { if (v) out.push([t(POINT_NAMES[k]), v]); };
  if (f.listed === "yes") add("listed", f.ticker || t("Listed"));
  else if (f.listed === "no") add("listed");
  add("cap"); add("valuation");
  add("revenue");
  if (trendText(f)) out.push([t("Revenue trend"), trendText(f)]);
  add("employees");
  add("funding"); add("standing"); add("profit"); add("founded");
  return out.slice(0, max);
}
function strengthCell(f, max = 4) {
  const lines = strengthLines(f || {}, max);
  if (!lines.length) return null;
  return h("dl", { class: "str-lines" }, f.group && h("div", { class: "str-group" }, t("Figures of its group")),
    lines.map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, v))));
}
const strengthWords = (c) => [...strengthLines(c.facts || {}, 12).map((x) => x.join(" ")), c.strength || ""].filter(Boolean).join(" · ");

// several of a list, ticked on and off, with a box to find one; saved when the panel closes
function pickMany(anchor, { label, options, value, onDone, cls = "" }) {
  let cur = [...(value || [])];
  const before = JSON.stringify(cur);
  const input = h("input", { type: "text", class: "sel-search-in", spellcheck: "false", autocomplete: "off", "aria-label": label, placeholder: t("Search") });
  const list = h("div", { class: "listbox sel-search-list", role: "listbox", "aria-label": label, "aria-multiselectable": "true" });
  const paint = () => {
    const q = input.value.trim().toLowerCase();
    const hits = options.filter((o) => !q || (o.name + " " + o.id).toLowerCase().includes(q));
    const rows = q ? hits : [...cur.map((id) => options.find((o) => o.id === id)).filter(Boolean), ...hits.filter((o) => !cur.includes(o.id))];
    list.replaceChildren(...(rows.length ? rows : []).map((o) => {
      const on = cur.includes(o.id);
      return h("button", { type: "button", role: "option", class: "lb-opt" + (on ? " on" : ""), "aria-selected": String(on), "data-value": o.id,
        onclick: () => { cur = on ? cur.filter((x) => x !== o.id) : [...cur, o.id]; paint(); const b = list.querySelector(`[data-value="${CSS.escape(o.id)}"]`); if (b) b.focus({ preventScroll: true }); } },
      h("span", { class: "lb-check" }, on ? icon("check") : null), h("span", { class: "lb-main" }, h("span", { class: "lb-label" }, o.name)));
    }), ...(rows.length ? [] : [h("div", { class: "sel-search-none" }, t("Nothing matches"))]));
  };
  input.addEventListener("input", paint);
  input.addEventListener("keydown", (e) => {
    const first = list.querySelector(".lb-opt");
    if (e.key === "ArrowDown" && first) { e.preventDefault(); first.focus(); }
    if (e.key === "Enter" && !e.isComposing && first) { e.preventDefault(); if (input.value.trim()) { first.click(); input.value = ""; paint(); input.focus(); } else closeFloat(); }
  });
  list.addEventListener("keydown", (e) => menuKeys(e, list, ".lb-opt"));
  paint();
  openFloat(anchor, h("div", { class: "sel-search dbv-pop " + cls }, h("div", { class: "sel-search-box" }, icon("search"), input), list),
    { minWidth: Math.max(240, anchor.offsetWidth), focus: input, onClose: () => { if (JSON.stringify(cur) !== before) onDone(cur); dbvAfterClose(); } });
}
const pickIndustries = (anchor, c, save) => pickMany(anchor, { label: t("Industry"), options: STR().industries, value: c.industries, onDone: save });

// ---------------------------------------------------------------- a company's page: the points, each edited on its own
const saveFacts = (c, facts, opts) => editCompany(c.id, { facts }, opts);
const isDay = (s) => /^(19|20)\d\d(-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?$/.test(s);

async function editPoint(c, k, tile) {
  const f = c.facts || {};
  if (k === "listed") {
    const set = (v) => () => saveFacts(c, { listed: v });
    openMenu(tile, [{ label: t("Listed"), icon: f.listed === "yes" ? "check" : null, onClick: set("yes") },
      { label: t("Not listed"), icon: f.listed === "no" ? "check" : null, onClick: set("no") },
      f.listed && "sep", f.listed && { label: t("Clear"), icon: "x", onClick: set("") }].filter(Boolean));
    return;
  }
  if (k === "standing") { pickMany(tile, { label: t("Standing"), options: STR().standing, value: f.standing, onDone: (v) => saveFacts(c, { standing: v }) }); return; }
  // what can't be saved is said in the dialog, which stays open with what was typed in it (the server's own checks,
  // jobhunt/strength.py, are worded for the AI)
  const refuse = (m) => (text) => m.notice(h("div", { class: "fm-notice", role: "alert" }, h("p", null, text)));
  const send = async (m, value) => { if (await saveFacts(c, { [k]: value }, { failed: refuse(m) })) m.close(true); };
  if (!MONEY_POINTS.includes(k) && k !== "employees") {
    await formModal({ title: t(POINT_NAMES[k]), ok: t("Save"), message: t("Leave it empty to clear it."),
      fields: [{ key: "v", label: t(POINT_NAMES[k]), value: f[k] == null ? "" : String(f[k]),
        placeholder: { ticker: t("e.g. NASDAQ: XHT"), funding: t("e.g. Series D, 2026-03"), founded: "1998" }[k] || "", max: 120 }],
      onOk: async ({ v }, m) => {
        if (k === "founded" && v && !(/^\d{4}$/.test(v) && +v >= 1000 && +v <= 2100)) { refuse(m)(t("Enter the year as four digits, for example {example}.", { example: "1998" })); return; }
        await send(m, v);
      } });
    return;
  }
  const money = MONEY_POINTS.includes(k), cur = f[k] || {};
  const plain = cur.value == null ? "" : money ? amountText(cur.value) : cur.value.toLocaleString("en-US");
  await formModal({ title: t(POINT_NAMES[k]), ok: t("Save"), message: t("Leave the value empty to clear it."), fields: [
    { key: "value", label: money ? t("Amount") : t("Number of people"), value: plain, placeholder: money ? t("e.g. 42.3 billion") : "23,000" },
    ...(money ? [{ key: "currency", label: t("Currency"), value: cur.currency || (strZh() ? "CNY" : "USD"), list: Object.keys(CURRENCY_ZH) }] : []),
    { key: "as_of", label: t("Date"), value: cur.as_of || "", placeholder: "2025-12", hint: t("a year, a month or a day") },
    { key: "source", label: t("Source"), value: cur.source || "", placeholder: "https://…", hint: t("optional") }],
  onOk: async (v, m) => {
    if (!v.value) { await send(m, null); return; }
    // the amount as it was shown is the figure it was, not the figure rounded for reading
    const n = v.value === plain ? cur.value : parseAmount(v.value);
    const no = n == null || Math.abs(n) > 1e16 ? t("Enter the amount as a number, for example {example}.", { example: money ? (strZh() ? "4237 亿" : "423.7 billion") : "23,000" })
      : n < 0 && k !== "profit" ? t("This figure cannot be negative.")
      : money && !/^[A-Za-z]{3}$/.test(v.currency) ? t("Enter the currency as a three-letter code, for example {example}.", { example: "CNY" })
      : v.as_of && !isDay(v.as_of) ? t("Enter the date as a year, a month or a day, for example {example}.", { example: "2025-12" })
      : v.source && !/^https?:\/\/\S+$/.test(v.source) ? t("Enter the source as a web address starting with https://.") : "";
    if (no) { refuse(m)(no); return; }
    await send(m, { value: n, ...(money ? { currency: v.currency.toUpperCase() } : {}), as_of: v.as_of, source: v.source });
  } });
}

function strengthCard(c) {
  const f = c.facts || {};
  const src = (k) => f[k] && f[k].source;
  const margin = f.revenue && f.profit && f.revenue.currency === f.profit.currency && f.revenue.as_of === f.profit.as_of && f.revenue.value > 0
    ? Math.round((f.profit.value / f.revenue.value) * 1000) / 10 : null;
  const extra = { revenue: f.growth != null && t("{x} on the year before", { x: trendText({ growth: f.growth }) }), profit: margin != null && t("{x}% of revenue", { x: margin }) };
  const tile = (k) => {
    const v = pointText(f, k), mine = (c.kept || []).includes("facts." + k);
    const host = src(k) ? siteName(src(k)) : "";
    return h("div", { class: "str-tile" + (v ? "" : " none") + (k === "standing" ? " wide" : ""), "data-point": k },
      h("button", { type: "button", class: "str-edit", "aria-label": t("Edit {name}", { name: t(POINT_NAMES[k]) }), onclick: (e) => editPoint(c, k, e.currentTarget) },
        h("span", { class: "str-k" }, t(POINT_NAMES[k])), h("span", { class: "str-v" }, v || t("Not filled in")),
        extra[k] && h("span", { class: "str-x" }, extra[k])),
      (f[k] && f[k].as_of || host || mine) && h("div", { class: "str-src" }, f[k] && f[k].as_of && h("span", null, t("as of {date}", { date: f[k].as_of })),
        f[k] && f[k].live && h("span", { class: "str-live" }, t("updates by itself")), host && h("a", { href: src(k), "data-ext": "", title: src(k) }, t("Source")), mine && h("span", null, t("yours: the AI leaves it"))));
  };
  const points = ["listed", ...(f.listed === "yes" || f.ticker ? ["ticker"] : []), ...(f.listed !== "no" || f.cap ? ["cap"] : []),
    ...(f.listed !== "yes" || f.valuation ? ["valuation"] : []), ...(f.listed !== "yes" || f.funding ? ["funding"] : []),
    "employees", "revenue", "profit", "assets", "founded", "standing"];
  return card(t("Strength"), t("its scale, results and standing, each figure with its date and source"), [
    f.group && h("p", { class: "muted card-p" }, t("These figures are those of the group it belongs to.")),
    h("div", { class: "str-grid" }, points.map(tile)),
    (c.strength || c.size) ? h("div", { class: "str-more" },
      hfield(t("Other notes on its strength"), c.strength, (v) => editCompany(c.id, { strength: v }, { repaint: false }), { hint: keptHint(c, "strength"), multiline: true, rows: 1 }),
      c.size && hfield(t("Notes on its size"), c.size, (v) => editCompany(c.id, { size: v }, { repaint: false }), { hint: keptHint(c, "size"), multiline: true, rows: 1 })) : null,
  ], { fold: "company-strength" });
}

// the industries on a company's page: chips and a button that opens the list
function industriesField(c) {
  const kept = keptHint(c, "industries");
  return h("div", { class: "field", id: "company-industries" }, h("label", null, t("Industry"), kept && h("span", { class: "hint" }, kept)),
    h("div", { class: "ind-field" }, (c.industries || []).length > 0 && industryChips(c.industries),
      h("button", { type: "button", class: "btn sm ghost", onclick: (e) => pickIndustries(e.currentTarget, c, (v) => editCompany(c.id, { industries: v })) },
        icon((c.industries || []).length ? "pen" : "plus"), (c.industries || []).length ? t("Change") : t("Select industries"))));
}
