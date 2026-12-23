// ================================================================ supporting documents (证明材料)
// The files careers sites ask to upload beside the resume (证件照, 成绩单, 获奖证书…): a page of the resume workspace,
// next to Applicant information. A copy of each is kept in the data folder (autofill/materials.py); the AI filling in
// an application uploads the one a field asks for. One card per kind that has documents, newest first.
const MT = { data: null, loading: false, error: "", stale: false };   // stale: the resume changed since (its entries are offered here)

async function loadMaterials() {
  if (MT.loading) return;
  MT.loading = true;
  MT.stale = false;
  try { MT.data = await api("GET", "/api/materials"); MT.error = ""; }
  catch (e) { MT.error = e.message; }
  finally { MT.loading = false; }
  if (W.ws === "resume" && ui.sel.kind === "materials") paintEditor({ keepScroll: true });
}

const mtKind = (id) => (MT.data.kinds.find((k) => k.id === id) || { name: id }).name;
const mtIsImage = (m) => ["jpg", "jpeg", "png", "gif", "webp", "bmp"].includes(m.ext);
const mtEntry = (id) => MT.data.entries.find((e) => e.id === id);

function mtSize(n) {
  if (n == null) return "";
  return n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`;
}

async function mtCall(method, url, bodyObj) {
  try { MT.data = await api(method, url, bodyObj); }
  catch (e) { toast(e.message, { warn: true }); return null; }
  if (ui.sel.kind === "materials") paintEditor({ keepScroll: true });
  return MT.data;
}

// the window's own file picker, then a copy of each picked file kept as a document of `kind`
async function addMaterials(kind) {
  let picked;
  try { picked = await api("POST", "/api/pick", { kind: "files" }); }
  catch (e) { toast(e.message, { warn: true }); return; }
  if (!picked.paths || !picked.paths.length) return;
  const before = new Set(MT.data.items.map((m) => m.id));
  const r = await mtCall("POST", "/api/materials", { paths: picked.paths, kind });
  if (!r) return;
  const fresh = r.added.filter((id) => !before.has(id));
  const lost = r.failed || [], some = fresh.length || !lost.length;
  toast([some && (fresh.length ? t("{n} document added", { n: fresh.length }, "{n} documents added") : t("These files are already in the list")),
    lost.length && t("Not added: {names}", { names: lost.map((x) => x.name).join(listSep()) })].filter(Boolean).join(" · "),
  lost.length ? { warn: true, ms: 7000 } : {});
  const first = fresh[0] && document.querySelector(`#editor [data-material="${CSS.escape(fresh[0])}"]`);
  if (first) first.scrollIntoView({ block: "center" });
}

function openMaterial(m) {
  api("POST", `/api/materials/${encodeURIComponent(m.id)}/open`, {}).catch((e) => toast(e.message, { warn: true }));
}

async function removeMaterial(m) {
  const ok = await modal({ title: t("Remove “{name}”?", { name: m.name }), danger: true, ok: t("Remove"),
    message: t("It leaves this list. The file is kept in the data folder's history.") });
  if (ok) mtCall("DELETE", `/api/materials/${encodeURIComponent(m.id)}`);
}

// name, kind, date and the resume entry a document proves, changed together: nothing is saved until Done
function editMaterial(m) {
  const root = $("#modal-root");
  const draft = { name: m.name, kind: m.kind, date: m.date, entry: m.entry };
  const name = h("input", { id: "mt-edit-name", value: draft.name, spellcheck: "false", maxlength: 120 });
  const kind = uiSelect({ id: "mt-edit-kind", label: t("Kind"), value: draft.kind,
    options: MT.data.kinds.map((k) => ({ value: k.id, label: t(k.name) })), onChange: (v) => { draft.kind = v; } });
  const dateBtn = h("button", { type: "button", class: "select month-pick", id: "mt-edit-date", "aria-haspopup": "dialog", "aria-label": t("Date") });
  const paintDate = () => dateBtn.replaceChildren(icon("calendar"),
    h("span", { class: "sel-label" + (draft.date ? "" : " ph") }, draft.date ? shortDate(draft.date) : t("Pick a month")), icon("chev"));
  paintDate();
  dateBtn.onclick = () => (Float.cur && Float.cur.anchor === dateBtn ? closeFloat()
    : openMonthPicker(dateBtn, t("Date"), draft.date || "", (v) => { draft.date = v; paintDate(); }));
  const sections = new Map((doc().sections || []).map((s) => [s.id, display(s.title) || s.id]));
  const entry = uiSelect({ id: "mt-edit-entry", label: t("Resume entry it proves"), value: draft.entry || "",
    options: [{ value: "", label: t("None") },
      ...MT.data.entries.map((e) => ({ value: e.id, label: e.title, group: sections.get(e.section) || e.section }))],
    onChange: (v) => { draft.entry = v; } });
  const close = () => { root.replaceChildren(); window.removeEventListener("keydown", onKey, true); };
  const doneBtn = h("button", { class: "btn primary" }, t("Done"));
  const save = async () => {
    const n = name.value.trim();
    if (!n) { name.focus(); toast(t("A document needs a name"), { warn: true }); return; }
    if (doneBtn.disabled) return;
    doneBtn.disabled = true; doneBtn.setAttribute("aria-busy", "true");
    if (await mtCall("PUT", `/api/materials/${encodeURIComponent(m.id)}`, { ...draft, name: n })) { close(); return; }
    doneBtn.disabled = false; doneBtn.removeAttribute("aria-busy");   // not saved: what was typed is still here
  };
  doneBtn.onclick = save;
  const onKey = (e) => {
    if (Float.cur) return;   // a picker or list open over the dialog answers its own keys
    if (e.key === "Escape") { e.stopPropagation(); close(); }
    if (e.key === "Enter" && !e.isComposing && e.target === name) { e.preventDefault(); save(); }
  };
  window.addEventListener("keydown", onKey, true);   // before the floats' own Escape (on document): a picker closes alone
  const field = (label, forId, control) => h("div", { class: "field" }, h("label", { for: forId }, label), control);
  root.replaceChildren(h("div", { class: "modal-back", onmousedown: besideDialog(() => close()) },
    h("div", { class: "modal mt-dialog", role: "dialog", "aria-modal": "true", "aria-labelledby": "mt-edit-title" },
      h("h3", { id: "mt-edit-title" }, t("Document details")),
      field(t("Name"), "mt-edit-name", name),
      h("div", { class: "grid2" }, field(t("Kind"), "mt-edit-kind", kind.el), field(t("Date"), "mt-edit-date", dateBtn)),
      field(t("Resume entry it proves"), "mt-edit-entry", entry.el),
      h("div", { class: "acts" }, h("button", { class: "btn", onclick: close }, t("Cancel")),
        doneBtn))));
  setTimeout(() => { name.focus(); name.select(); }, 0);
}

function materialRow(m) {
  const thumb = h("button", { type: "button", class: "mt-thumb" + (mtIsImage(m) ? " img" : ""), tabindex: "-1", "aria-hidden": "true",
    onclick: () => openMaterial(m) },
    m.missing ? icon("alert")
      : mtIsImage(m) ? h("img", { src: `/api/materials/${encodeURIComponent(m.id)}/file`, alt: "", loading: "lazy", decoding: "async" })
        : [icon("file"), h("span", { class: "mt-ext" }, m.ext.toUpperCase())]);
  const e = m.entry && mtEntry(m.entry);
  const meta = [
    m.date && h("span", null, shortDate(m.date)),
    m.missing ? h("span", { class: "mt-missing" }, t("The file is missing")) : h("span", null, `${m.ext.toUpperCase()} ${mtSize(m.size)}`),
    e && h("span", { class: "mt-entry" }, icon("link"), h("span", { class: "mt-entry-t" }, e.title)),
  ].filter(Boolean);
  const more = h("button", { type: "button", class: "btn icon sm ghost mt-more", "aria-label": t("More actions for “{name}”", { name: m.name }),
    "aria-haspopup": "menu" }, icon("more"));
  more.onclick = () => openMenu(more, [
    { label: t("Open"), icon: "external", onClick: () => openMaterial(m), disabled: m.missing },
    { label: t("Edit details"), icon: "pen", onClick: () => editMaterial(m) },
    "sep",
    { label: t("Remove"), icon: "trash", danger: true, onClick: () => removeMaterial(m) },
  ], { focusFirst: true });
  return h("div", { class: "mt-row" + (m.missing ? " missing" : ""), "data-material": m.id },
    thumb,
    h("button", { type: "button", class: "mt-main", onclick: () => editMaterial(m), "aria-label": t("Edit details of “{name}”", { name: m.name }) },
      h("span", { class: "mt-name" }, m.name), h("span", { class: "mt-meta" }, meta)),
    h("button", { type: "button", class: "btn icon sm ghost mt-open", "aria-label": t("Open “{name}”", { name: m.name }),
      disabled: m.missing, onclick: () => openMaterial(m) }, icon("external")),
    more);
}

function addMenu(anchor) {
  openMenu(anchor, [{ header: t("Add to") }, ...MT.data.kinds.map((k) => ({ label: t(k.name), onClick: () => addMaterials(k.id) }))],
    { focusFirst: true });
}

// the resume workspace's page (its outline's "Supporting documents")
function materialsPage() {
  if (!MT.data) {
    if (MT.error) return [h("div", { class: "ed-head" }, h("h1", null, t("Supporting documents"))), loadFailed(MT.error, loadMaterials)];
    loadMaterials();
    return h("div", { class: "muted" }, t("Loading…"));
  }
  if (MT.stale) loadMaterials();
  const addBtn = h("button", { type: "button", class: "btn sm", id: "mt-add", "aria-haspopup": "menu" }, icon("plus"), t("Add documents"));
  addBtn.onclick = () => addMenu(addBtn);
  const head = h("div", { class: "ed-head mt-head" }, h("h1", null, t("Supporting documents")), h("span", { class: "spacer" }),
    MT.data.items.length > 0 && h("button", { type: "button", class: "btn sm ghost", id: "mt-folder",
      onclick: () => api("POST", "/api/reveal", { path: MT.data.folder + "/materials.json" }).catch(() => {}) }, icon("folderOpen"), t("Show in folder")),
    addBtn);
  const lead = h("p", { class: "muted fx-lead" }, t("Documents careers sites ask you to upload beside the resume, such as an ID photo, transcripts and certificates. A copy of each is kept with your data; when filling in an application, the AI uploads the one a field asks for."));
  if (!MT.data.items.length) {
    return [head, lead, h("div", { class: "card mt-empty" },
      h("p", null, t("No documents yet.")),
      h("p", { class: "muted" }, t("Add your ID photo, transcripts and certificates once; every application can use them.")))];
  }
  const cards = MT.data.kinds.map((k) => {
    const list = MT.data.items.filter((m) => m.kind === k.id);
    if (!list.length) return null;
    return card(t(k.name), k.sensitive ? t("upload only; the AI never reads their content") : null,
      h("div", { class: "mt-list" }, list.map(materialRow)),
      { cls: "fx-card mt-card", count: list.length, actions: h("button", { type: "button", class: "btn icon sm ghost mt-add-kind", "data-kind": k.id,
        "aria-label": t("Add documents to “{kind}”", { kind: t(k.name) }), onclick: () => addMaterials(k.id) }, icon("plus")) });
  });
  return [head, lead, cards];
}
