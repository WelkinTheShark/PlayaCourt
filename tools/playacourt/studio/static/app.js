"use strict";
/* Playa Court Studio page. All data lives on the server (the workbook); this page only
   shows it and sends edits. Card previews are drawn by the server from the print template. */

const $ = (s, el) => (el || document).querySelector(s);
const $$ = (s, el) => [...(el || document).querySelectorAll(s)];
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const BAND = {King: "#D9A93A", Queen: "#4F8CC0", Knight: "#D9653A", Page: "#5FB37E", Joker: "#9B62C9"};
const SCALE = 0.44;                       // preview size: the 750 x 1050 card at 44%
const ART_BOX = {std: [18, 124, 714, 440], full: [0, 0, 750, 1050]};   // where the art shows, in card px

let S = null;            // state from the server
let view = "cards";
let sel = null;          // selected card ID
let draft = {};          // unsaved field edits for the selected card
let saving = false, saveTimer = 0, previewTimer = 0, previewSeq = 0;
let importRes = null, decisions = {};
let lastExport = null;

// ---------- server ----------
async function api(path, body, raw) {
  const opt = {method: body === undefined && !raw ? "GET" : "POST", headers: {"X-Studio": "1"}};
  if (raw) { opt.body = raw.data; opt.headers["Content-Type"] = "application/octet-stream"; opt.headers["X-Name"] = encodeURIComponent(raw.name || "file"); }
  else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
  let r, data;
  try { r = await fetch(path, opt); data = await r.json(); }
  catch (e) { throw new Error("The Studio isn't running. Start tools/studio.bat again, then reload this page."); }
  if (!r.ok) { const err = new Error(data.error || "Something went wrong."); err.data = data; throw err; }
  return data;
}
let toastTimer = 0;
function toast(msg, cls) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast " + (cls || ""); t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, cls === "err" ? 9000 : 3500);
}
const fail = e => toast(e.message, "err");
function saveState(text, cls) { const el = $("#saveState"); el.textContent = text; el.className = "save-state " + (cls || ""); }
function setState(s) { S = s; renderChrome(); }
const card = id => S.cards.find(c => c.card_id === id);
function putCard(c) { const i = S.cards.findIndex(x => x.card_id === c.card_id); if (i >= 0) S.cards[i] = c; else S.cards.push(c); }

// ---------- chrome ----------
function renderChrome() {
  $("#source").textContent = S.source === "google" ? "Google Sheet" : "Local file";
  $("#source").className = "pill on";
  $("#source").title = S.source === "google" ? "Edits are written straight to the Playa Court Cards sheet" : "Edits are saved in private/data/book.json on this computer";
  const need = Object.entries(S.needs_upgrade || {});
  const b = $("#banner");
  if (need.length) {
    b.hidden = false;
    b.innerHTML = `The sheet is missing some columns or tabs the Studio uses (${esc(need.map(([t, c]) => `${t}: ${c.length}`).join(", "))}). <button class="btn sm pri" id="bUpgrade">Add them now</button>`;
    $("#bUpgrade").onclick = async () => { try { setState(await api("/api/upgrade", {})); show(view); toast("Sheet updated.", "ok"); } catch (e) { fail(e); } };
  } else b.hidden = true;
  const errs = S.cards.filter(c => c._errors.length && c.status !== "withdrawn").length;
  $$("#tabs button").forEach(btn => {
    btn.classList.toggle("on", btn.dataset.view === view);
    if (btn.dataset.view === "cards") btn.innerHTML = "Cards" + (errs ? `<span class="n" title="Cards with errors">${errs}</span>` : "");
  });
}
function show(v) {
  if (v !== view) flushSave();
  view = v;
  try { localStorage.setItem("pc-view", v); } catch (e) {}
  $$(".view").forEach(s => { s.hidden = s.id !== "view-" + v; });
  renderChrome();
  ({import: renderImport, cards: renderCards, camps: renderCamps, print: renderPrint, settings: renderSettings})[v]();
}

// ---------- cards: list ----------
function listMatches(c) {
  const q = $("#q").value.trim().toLowerCase(), fs = $("#fStatus").value, ff = $("#fFlag").value;
  if (fs ? c.status !== fs : c.status === "withdrawn") return false;
  if (q && ![c.card_id, c.name, c.camp, c.camp_raw, c.ability, c.ability2, c.tag1, c.tag2, c.class].join(" ").toLowerCase().includes(q)) return false;
  if (ff === "errors" && !c._errors.length) return false;
  if (ff === "review" && !c.review_note) return false;
  if (ff === "noart" && c.art_file_id) return false;
  if (ff === "stale" && !c._stale) return false;
  if (ff === "ultra" && !c._full) return false;
  return true;
}
function rowHTML(c) {
  const tags = [c.tag1, c.tag2].filter(Boolean).map(t => `[${t}]`).join(" ");
  const dots = (c._errors.length ? `<span class="dot err" title="${esc(c._errors.join("\n"))}"></span>` : "")
    + (c._warnings.length ? `<span class="dot warn" title="${esc(c._warnings.join("\n"))}"></span>` : "")
    + (c.review_note ? `<span class="dot look" title="${esc(c.review_note)}"></span>` : "")
    + (c.art_file_id ? "" : `<span class="dot art" title="No art yet"></span>`);
  return `<div class="crow${c.card_id === sel ? " sel" : ""}" data-id="${esc(c.card_id)}">
    <div class="bar" style="background:${BAND[c.class] || "#5a534b"}"></div>
    <div><div class="t">${esc(c.name)}${c._locked ? " 🔒" : ""}${c._full ? " ✦" : ""}</div>
      <div class="s">${esc(c.card_id)} · ${esc([c.class || "no class", c.power, tags, c.camp || (c.class ? "Rogue" : "")].filter(Boolean).join(" · "))}</div></div>
    <div class="r"><span class="st ${esc(c.status)}">${esc(c.status)}</span><div class="dots">${dots}</div></div></div>`;
}
function renderList() {
  const shown = S.cards.filter(listMatches);
  $("#cardList").innerHTML = shown.map(rowHTML).join("") || `<div class="empty">No cards match.</div>`;
  $("#count").textContent = `${shown.length} of ${S.cards.length} cards`;
}
function renderCards() {
  const fs = $("#fStatus");
  if (!fs.options.length) fs.innerHTML = `<option value="">All but withdrawn</option>` + S.lists.statuses.map(s => `<option>${s}</option>`).join("");
  renderList();
  if (sel && !card(sel)) sel = null;
  if (sel) renderDetail(); else $("#detail").innerHTML = `<div class="empty">Pick a card on the left.</div>`;
}
function select(id) { flushSave(); sel = id; draft = {}; try { localStorage.setItem("pc-sel", id); } catch (e) {} renderList(); renderDetail(); }

// ---------- cards: detail ----------
const cur = k => (k in draft ? draft[k] : (card(sel)[k] || ""));
const opts = (list, v) => list.map(o => `<option value="${esc(o)}"${o === v ? " selected" : ""}>${esc(o) || "—"}</option>`).join("");
function why(src) {
  const v = card(sel)[src] || "";
  return `<select class="why${["Known", "Balance", "Form", "Ethos"].includes(v) ? " mine" : ""}" data-f="${src}" title="Why this value. Known / Balance / Form / Ethos = yours: drafting never changes it. AI draft / Placeholder = may be redrafted.">${opts([""].concat(S.lists.sources), v)}</select>`;
}
function field(key, label, cls, kind, extra) {
  const v = cur(key), src = {class: "class_src", camp: "camp_src", power: "power_src", tag1: "tags_src", ability: "ability_src", flavor: "flavor_src", art_brief: "art_src"}[key];
  let input;
  if (kind && kind.list) input = `<select data-f="${key}">${opts(kind.list, v)}</select>`;
  else if (kind === "area") input = `<textarea data-f="${key}" rows="${(extra && extra.rows) || 2}" ${(extra && extra.attr) || ""}>${esc(v)}</textarea>`;
  else input = `<input type="text" data-f="${key}" value="${esc(v)}" ${(extra && extra.attr) || ""}>`;
  return `<label class="fl ${cls || ""}">${esc(label)}${(extra && extra.count) ? ` <span class="cnt" data-cnt="${key}"></span>` : ""}${src ? why(src) : ""}${input}</label>`;
}
function renderDetail() {
  const c = card(sel);
  if (!c) return;
  const L = S.lists, lock = c._locked;
  const facts = [["Class they picked", c.class_requested], ["Camp they wrote", c.camp_raw], ["Known for", [c.known_for_1, c.known_for_2, c.known_for_3].filter(Boolean).join(" · ")], ["Other answers", c.form_extras]]
    .filter(x => x[1]).map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("");
  const photo = c._photo ? (c._consent ? `<a href="${esc(c._photo)}" target="_blank" rel="noopener">Open reference photo</a> · consent: <b>yes</b>` : `Reference photo on file · consent: <b>no</b>, so don't use it for AI art`) : "No reference photo";
  $("#detail").innerHTML = `<div class="dgrid">
  <div class="pcol">
    <div class="prev" id="prev"><iframe id="frame" src="/card-frame" title="Card preview"></iframe><div class="pan" id="pan" title="Drag to move the art. Scroll to zoom."></div><div class="safe" id="safe" hidden></div><div class="dropmsg">Drop the art here</div></div>
    <div class="under">
      <div class="zoom"><span>Art zoom</span><input type="range" id="zoom" min="1" max="3" step="0.01"><button class="btn sm" id="bResetArt" title="Back to the default framing">Reset</button></div>
      <div class="row tight"><label class="btn sm">Upload art…<input type="file" id="fArt" accept="image/*" hidden></label>
        <label class="check"><input type="checkbox" id="cSafe"> Show print safe area</label></div>
      <p class="hint">Drop or paste an image onto the card, or drag the art to reframe it.</p>
      <h2>Make card files</h2>
      <div class="vers">
        <button class="btn" data-kinds="display" title="1500 × 2100, rounded corners, transparent. For screens and the website.">Display</button>
        <button class="btn" data-kinds="trim" title="1500 × 2100, square corners. For printing without bleed.">Print, no bleed</button>
        <button class="btn" data-kinds="bleed" title="With the bleed from Settings (default 1650 × 2250).">Print, with bleed</button>
        <button class="btn" data-kinds="mpc" title="Exactly 1644 × 2244: the MakePlayingCards template.">MakePlayingCards</button>
        <button class="btn pri all" data-kinds="display,trim,bleed,mpc">All four versions</button>
      </div>
      <div class="files" id="files"></div>
    </div>
  </div>
  <div>
    <div class="dhead">
      <h1>${esc(c.card_id)} · <span id="hName">${esc(c.name)}</span></h1>
      <select data-f="status" title="Status">${opts(L.statuses, c.status)}</select>
      <label class="check" title="Locked cards are left alone by drafting, intake, new art and rendering"><input type="checkbox" data-f="locked" data-yes="yes" ${lock ? "checked" : ""}> Locked</label>
      ${c.status !== "approved" && c.status !== "printed" ? `<button class="btn sm" id="bApprove">Approve</button>` : ""}
    </div>
    <ul class="msgs" id="msgs"></ul>
    <fieldset id="fs" style="border:0;padding:0;margin:0;min-width:0" ${lock ? "disabled" : ""}>
    <div class="sec"><h2>Card</h2><div class="g">
      ${field("name", "Name on the card", "c6")}
      ${field("class", "Class", "c3", {list: [""].concat(L.classes)})}
      ${field("power", "Power", "c3", null, {attr: 'inputmode="numeric" maxlength="2"'})}
      ${field("camp", "Camp (blank = Rogue)", "c6")}
      ${field("badge", "Badge", "c2", null, {attr: 'maxlength="3"'})}
      ${field("rarity", "Rarity", "c4", {list: L.rarities})}
      ${field("tag1", "Tag 1", "c3", {list: [""].concat(L.tags)})}
      ${field("tag2", "Tag 2", "c3", {list: [""].concat(L.tags)})}
      ${field("scope", "Scope", "c3", {list: L.scopes})}
      ${field("timing", "Timing", "c3", {list: L.timings})}
      ${field("ability", "Ability", "", "area", {count: true, rows: 2})}
      ${field("label2", "Second ability: label", "c4", null, {attr: 'list="labelIdeas" placeholder="(none)"'})}
      ${field("ability2", "Second ability (optional, shares the box)", "c8", "area", {rows: 1})}
      ${field("flavor", "Flavor text", "")}
      ${field("edition", "Edition", "c6", {list: L.editions})}
      ${field("ability_value", "Ability value (balance estimate)", "c6")}
      <datalist id="labelIdeas"><option>Self:<option>Aura:<option>This round:<option>If this wins:<option>If this loses:<option>When played:<option>Once per game:</datalist>
    </div>${c._camp_row ? `<p class="hint">Member of <b>${esc(c._camp_row)}</b> on the Camps tab. Camp and badge follow it unless you edit them here.</p>` : ""}</div>
    <div class="sec"><h2>About this person</h2>
      ${facts ? `<dl class="form-facts">${facts}</dl>` : `<p class="hint">No sign-up answers (made in the Studio).</p>`}
      <div class="g" style="margin-top:12px">
      ${field("my_input", "What I know about them", "", "area")}
      ${field("guidelines", "Card guidelines (instructions for this card's rules)", "", "area")}
      ${field("balance_notes", "Balance notes", "", "area", {rows: 1})}
      </div>${c.ai_notes ? `<p class="hint"><b>Draft notes:</b> ${esc(c.ai_notes)}</p>` : ""}</div>
    <div class="sec"><h2>Art</h2><div class="g">
      ${field("art_brief", "Art brief: who, doing what, where", "", "area")}
      ${field("art_notes", "Art notes: pose, outfit, props, mood", "", "area")}
    </div>
      <h2>Midjourney prompt</h2>
      <div class="prompt" id="prompt"></div>
      <div class="row"><button class="btn pri" id="bCopy" type="button">Copy prompt</button><span class="muted" id="photo">${photo}</span></div>
      <ul class="parts" id="parts"></ul>
      <p class="hint">Run it in Midjourney yourself, then drop your pick onto the card. To change the prompt, edit the brief, the notes, the camp's art fields or the art style in Settings.</p>
    </div>
    </fieldset>
  </div></div>`;
  $("#frame").addEventListener("load", () => { refreshPreview(); });
  syncMeta(c);
  placeArtTools();
}
function syncMeta(c, pv) {
  // Everything derived from the card that can change while you type: messages, counts, why chips, prompt.
  const errs = pv ? pv._errors : c._errors, warns = pv ? pv._warnings : c._warnings;
  const li = [].concat(errs.map(e => `<li class="err">${esc(e)}</li>`), warns.map(w => `<li>${esc(w)}</li>`));
  if (c.review_note) li.unshift(`<li class="look">${esc(c.review_note)} <button class="btn sm" id="bClearNote">Done, clear</button></li>`);
  if (c._locked) li.unshift(`<li class="look">Locked: untick Locked to edit.</li>`);
  if (!li.length) li.push(`<li class="ok">No problems found.</li>`);
  $("#msgs").innerHTML = li.join("");
  const cl = $("#bClearNote"); if (cl) cl.onclick = () => edit("review_note", "", true);
  const len = cur("ability").length, cnt = $('[data-cnt="ability"]');
  if (cnt) { cnt.textContent = `${len} / 135`; cnt.classList.toggle("over", len > 135); }
  $("#prompt").textContent = pv ? pv._prompt : c._prompt;
  $("#parts").innerHTML = (pv ? pv._parts : c._parts).map(([k, v]) => `<li><b>${esc(k)}:</b> ${esc(v)}</li>`).join("");
  $("#hName").textContent = cur("name");
  if (!pv) $$("select.why").forEach(w => { if (document.activeElement !== w && !(w.dataset.f in draft)) { w.value = c[w.dataset.f] || ""; w.classList.toggle("mine", ["Known", "Balance", "Form", "Ethos"].includes(w.value)); } });
}
function edit(key, value, now) {
  draft[key] = value;
  saveState("Unsaved…");
  clearTimeout(previewTimer); previewTimer = setTimeout(refreshPreview, 140);
  clearTimeout(saveTimer); saveTimer = setTimeout(save, now ? 0 : 650);
}
async function save() {
  clearTimeout(saveTimer);
  if (saving || !sel || !Object.keys(draft).length) return;
  const id = sel, sending = draft; draft = {}; saving = true; saveState("Saving…");
  Object.assign(card(id), sending);      // so anything read while the save is in flight sees the new values
  try {
    const c = await api(`/api/card/${encodeURIComponent(id)}`, {fields: sending});
    putCard(c);
    saveState("Saved ✓", "ok");
    if (id === sel) {
      if (!Object.keys(draft).length) syncMeta(c);
      if ("locked" in sending || "status" in sending || "edition" in sending) { if (!Object.keys(draft).length) renderDetail(); }
    }
    renderList(); renderChrome();
  } catch (e) {
    if (id === sel) draft = Object.assign(sending, draft);     // keep the edit on screen and retry on the next change
    saveState("Not saved", "err"); fail(e);
  } finally {
    saving = false;
    if (Object.keys(draft).length && $("#saveState").className.indexOf("err") < 0) save();
  }
}
function flushSave() { if (Object.keys(draft).length) save(); }

async function refreshPreview() {
  const frame = $("#frame");
  if (!frame || !sel || !frame.contentDocument || !frame.contentDocument.body) return;
  const seq = ++previewSeq;
  try {
    const pv = await api("/api/preview", {id: sel, fields: draft});
    if (seq !== previewSeq || !$("#frame")) return;
    const doc = frame.contentDocument;
    doc.body.innerHTML = pv.html;
    if (frame.contentWindow.whenReady) frame.contentWindow.whenReady();
    syncMeta(card(sel), pv);
    placeArtTools(pv._full);
  } catch (e) { /* the save path reports problems */ }
}

// ---------- art placement ----------
function artImg() { const f = $("#frame"); return f && f.contentDocument ? f.contentDocument.querySelector("img.art") : null; }
function focusNow() {
  const m = /(-?[\d.]+)%\s+(-?[\d.]+)%/.exec(cur("art_focus") || "");
  return {x: m ? +m[1] : 50, y: m ? +m[2] : 30, z: Math.min(3, Math.max(1, parseFloat(cur("art_zoom")) || 1))};
}
function placeArtTools(full) {
  const c = card(sel); if (!c) return;
  const isFull = full === undefined ? c._full : full;
  const [x, y, w, h] = ART_BOX[isFull ? "full" : "std"];
  const pan = $("#pan"); if (!pan) return;
  Object.assign(pan.style, {left: x * SCALE + "px", top: y * SCALE + "px", width: w * SCALE + "px", height: h * SCALE + "px"});
  const has = !!c.art_file_id, z = $("#zoom");
  pan.style.display = has && !c._locked ? "" : "none";
  z.disabled = !has || c._locked; $("#bResetArt").disabled = z.disabled;
  if (document.activeElement !== z) z.value = focusNow().z;
}
function applyArt(f, commit) {
  f.x = Math.min(100, Math.max(0, f.x)); f.y = Math.min(100, Math.max(0, f.y)); f.z = Math.min(3, Math.max(1, f.z));
  const img = artImg(), pos = `${f.x.toFixed(1)}% ${f.y.toFixed(1)}%`;
  if (img) { img.style.objectPosition = pos; img.style.transformOrigin = pos; img.style.transform = `scale(${f.z.toFixed(2)})`; }
  $("#zoom").value = f.z;
  if (commit) {
    draft.art_focus = pos; draft.art_zoom = f.z > 1.004 ? f.z.toFixed(2) : "";
    saveState("Unsaved…"); clearTimeout(saveTimer); saveTimer = setTimeout(save, 300);
  }
}
function initPan() {
  let start = null;
  document.addEventListener("pointerdown", e => {
    if (e.target.id !== "pan") return;
    const img = artImg(); if (!img || !img.naturalWidth) return;
    e.target.setPointerCapture(e.pointerId);
    const bw = img.clientWidth, bh = img.clientHeight, s = Math.max(bw / img.naturalWidth, bh / img.naturalHeight), f = focusNow();
    // How far the picture can slide for a 100% change in the crop point: the slack from "cover", plus the zoom.
    start = {px: e.clientX, py: e.clientY, f, rx: img.naturalWidth * s - bw + bw * (f.z - 1), ry: img.naturalHeight * s - bh + bh * (f.z - 1), cur: f};
    e.preventDefault();
  });
  document.addEventListener("pointermove", e => {
    if (!start) return;
    const dx = (e.clientX - start.px) / SCALE, dy = (e.clientY - start.py) / SCALE;
    start.cur = {x: start.f.x - (start.rx > 1 ? dx * 100 / start.rx : 0), y: start.f.y - (start.ry > 1 ? dy * 100 / start.ry : 0), z: start.f.z};
    applyArt(start.cur, false);
  });
  const end = () => { if (start) { applyArt(start.cur, true); start = null; } };
  document.addEventListener("pointerup", end); document.addEventListener("pointercancel", end);
  document.addEventListener("wheel", e => {
    if (e.target.id !== "pan") return;
    e.preventDefault();
    const f = focusNow(); f.z *= 1 - Math.sign(e.deltaY) * 0.04; applyArt(f, true);
  }, {passive: false});
}
async function uploadArt(file) {
  if (!file || !sel) return;
  if (!/^image\//.test(file.type)) return toast("That isn't an image file.", "err");
  flushSave(); saveState("Uploading art…");
  try {
    const c = await api(`/api/card/${encodeURIComponent(sel)}/art`, undefined, {data: file, name: file.name});
    putCard(c); delete draft.art_zoom; saveState("Saved ✓", "ok"); renderList(); syncMeta(c); refreshPreview();
    toast(`Art set for ${c.name}. Drag it to frame it.`, "ok");
  } catch (e) { saveState("Not saved", "err"); fail(e); }
}
async function renderKinds(btn) {
  await save();
  const kinds = btn.dataset.kinds.split(","), was = btn.textContent;
  btn.disabled = true; btn.textContent = "Rendering…";
  try {
    const r = await api(`/api/card/${encodeURIComponent(sel)}/render`, {kinds});
    putCard(r.card); renderList();
    $("#files").innerHTML = r.files.map(f => `<a href="${esc(f.url)}" download>⬇ ${esc(f.name)} <span class="muted">(${esc(f.label)})</span></a>`).join("")
      + `<div class="row tight"><button class="btn sm" data-open="${esc(r.files[0].path)}">Open folder</button>${r.saved ? `<span class="muted">Also saved to ${esc(r.saved)}</span>` : ""}</div>`;
    if (r.files.length === 1) { const a = document.createElement("a"); a.href = r.files[0].url; a.download = r.files[0].name; a.click(); }
    toast(r.files.length === 1 ? `${r.files[0].name} downloaded.` : `${r.files.length} versions made.`, "ok");
  } catch (e) { fail(e); }
  btn.disabled = false; btn.textContent = was;
}

// ---------- import ----------
const ACTION_LABEL = {add: "Add as a new card", update: "Update the existing card", ignore: "Ignore, and don't ask again", skip: "Decide later"};
function renderImport() {
  $("#bCheckDrive").disabled = S.source !== "google";
  $("#bCheckDrive").title = S.source === "google" ? "Reads the Form responses sheet named in Settings" : "Local mode: load or paste the responses CSV instead";
  if (!importRes) { $("#importResult").innerHTML = ""; return; }
  const r = importRes, L = S.lists;
  const showDone = $("#cShowDone") ? $("#cShowDone").checked : false;
  const entryHTML = e => {
    const d = decisions[e.key];
    let body = "";
    if (e.proposal && d.action === "add") {
      const p = e.proposal, camp = p.camp;
      const campOpts = [];
      if (camp.kind === "existing") campOpts.push(["existing", `${camp.camp} (already on the Camps tab)`]);
      if (camp.kind === "near") campOpts.push(["near", `Same camp as ${camp.camp} (keep “${e.form.camp_raw}” as an alias)`]);
      if (camp.kind === "rogue") campOpts.push(["rogue", "Rogue: no camp"]);
      if (e.form.camp_raw && camp.kind !== "existing") campOpts.push(["new", `New camp “${e.form.camp_raw}”`]);
      if (camp.kind !== "rogue") campOpts.push(["rogue", "Rogue: no camp"]);
      const src = p.tags.map(t => `[${esc(t.tag)}] from ${esc(t.source)}`).join(" · ") || "No tag keywords found in their answers";
      body = `<div class="props">
        <label>Class<select data-k="${esc(e.key)}" data-d="class">${opts([""].concat(L.classes), d.class)}</select></label>
        <label>Tag 1<select data-k="${esc(e.key)}" data-d="tag1">${opts([""].concat(L.tags), d.tag1)}</select></label>
        <label>Tag 2<select data-k="${esc(e.key)}" data-d="tag2">${opts([""].concat(L.tags), d.tag2)}</select></label>
        <label>Camp<select data-k="${esc(e.key)}" data-d="campKind">${campOpts.map(([k, t]) => `<option value="${k}"${k === d.camp.kind ? " selected" : ""}>${esc(t)}</option>`).join("")}</select></label>
      </div><p class="hint">${src}${d.camp.kind === "new" ? ` · proposed badge <b>${esc(d.camp.badge || "?")}</b> (edit it on the Camps tab)` : ""}</p>`;
    } else if (e.diff.length && d.action === "update") {
      body = `<table class="diff">${e.diff.map(x => `<tr><td>${esc(x.label)}</td><td class="old">${esc(x.old) || "(blank)"}</td><td class="new">${esc(x.new) || "(blank)"}</td></tr>`).join("")}</table>`;
    }
    const who = e.match ? `${e.match_why ? esc(e.match_why) + " as " : ""}<b>${esc(e.match)}</b> ${esc((card(e.match) || {}).name || "")}` : esc(e.match_why);
    const known = [e.form.known_for_1, e.form.known_for_2, e.form.known_for_3].filter(Boolean).join(" · ");
    return `<div class="entry${d.action === "skip" || d.action === "ignore" ? " off" : ""}">
      <div><span class="flag ${e.flag}">${e.flag}</span><div class="hint">${esc(e.timestamp || "row " + e.row)}</div></div>
      <div><div class="nm">${esc(e.name)}</div>
        <div class="muted">${esc([e.form.class_requested, e.form.camp_raw && "camp: " + e.form.camp_raw, known && "known for: " + known].filter(Boolean).join(" · "))}</div>
        ${who ? `<div class="hint">${who}</div>` : ""}${e.note ? `<div class="hint">${esc(e.note)}</div>` : ""}${body}</div>
      <div><select data-k="${esc(e.key)}" data-d="action" ${e.actions.length < 2 ? "disabled" : ""}>${e.actions.map(a => `<option value="${a}"${a === d.action ? " selected" : ""}>${esc(a === "update" && e.match ? "Update " + e.match : ACTION_LABEL[a])}</option>`).join("")}</select></div></div>`;
  };
  const order = {new: 0, duplicate: 1, changed: 2, imported: 3};
  const list = r.entries.filter(e => showDone || e.flag !== "imported").sort((a, b) => order[a.flag] - order[b.flag]);
  const todo = r.entries.filter(e => !["skip"].includes(decisions[e.key].action)).length;
  $("#importResult").innerHTML = `
    <div class="sum"><span class="flag new">${r.counts.new} new</span><span class="flag duplicate">${r.counts.duplicate} duplicate</span>
      <span class="flag changed">${r.counts.changed} changed</span><span class="flag imported">${r.counts.imported} already in</span>
      <label class="check"><input type="checkbox" id="cShowDone" ${showDone ? "checked" : ""}> Show the ones already in</label></div>
    <details class="mapping"><summary>From ${esc(r.source)}. Check how the form's questions were read</summary>
      <table>${Object.entries(r.mapping).map(([k, h]) => `<tr><td>${esc(h)}</td><td>→ ${esc(S.lists.headers[k] || k.replace(/_/g, " "))}</td></tr>`).join("")}
      ${r.extras.length ? `<tr><td>${esc(r.extras.join(", "))}</td><td>→ kept under “Form extras”</td></tr>` : ""}</table>
      <p class="hint">Contact details and photo links go to the private People tab and are not shown here.</p></details>
    ${list.map(entryHTML).join("") || `<div class="empty">Nothing new. Every response is already in.</div>`}
    <div class="sticky-apply"><button class="btn pri big" id="bApply" ${todo ? "" : "disabled"}>Apply ${todo} decision${todo === 1 ? "" : "s"}</button>
      <span class="muted">Nothing is written until you apply.</span></div>`;
}
function defaultDecisions(r) {
  decisions = {};
  for (const e of r.entries) {
    const p = e.proposal;
    decisions[e.key] = {action: e.action};
    if (p) Object.assign(decisions[e.key], {class: p.class || "", tag1: (p.tags[0] || {}).tag || "", tag2: (p.tags[1] || {}).tag || "", camp: Object.assign({}, p.camp)});
  }
}
async function checkImport(csv) {
  $("#importResult").innerHTML = `<div class="empty">Reading sign-ups…</div>`;
  try { importRes = await api("/api/import/check", {csv: csv || ""}); defaultDecisions(importRes); renderImport(); }
  catch (e) { importRes = null; $("#importResult").innerHTML = ""; fail(e); }
}
async function applyImport() {
  const btn = $("#bApply"); btn.disabled = true; btn.textContent = "Applying…";
  try {
    const out = await api("/api/import/commit", {decisions});
    const rep = out.report; setState(out.state); importRes = null;
    const lines = [];
    if (rep.added.length) lines.push(`<li class="ok"><b>Added ${rep.added.length}:</b> ${esc(rep.added.join(", "))}</li>`);
    if (rep.updated.length) lines.push(`<li class="ok"><b>Updated ${rep.updated.length}:</b> ${esc(rep.updated.join(", "))}. Each is marked “needs a look”.</li>`);
    if (rep.ignored.length) lines.push(`<li class="ok"><b>Ignored ${rep.ignored.length}:</b> ${esc(rep.ignored.join(", "))} (recorded on the Intake log tab)</li>`);
    if (rep.new_camps.length) lines.push(`<li><b>New camps to fill in:</b> ${esc(rep.new_camps.join(", "))} <button class="btn sm" data-go="camps">Open Camps</button></li>`);
    if (rep.aliases.length) lines.push(`<li class="ok"><b>Aliases added:</b> ${esc(rep.aliases.join(", "))}</li>`);
    if (rep.rogues.length) lines.push(`<li class="ok"><b>Rogues (no real camp):</b> ${esc(rep.rogues.join(", "))}</li>`);
    rep.errors.forEach(x => lines.push(`<li class="err">${esc(x)}</li>`));
    $("#importResult").innerHTML = `<ul class="msgs" style="margin-top:16px">${lines.join("") || `<li class="ok">Nothing to do.</li>`}</ul>
      <div class="row"><button class="btn pri" data-go="cards">Review the cards</button></div>`;
    if (rep.added.length) { $("#fStatus").value = ""; sel = rep.added[0].split(" ")[0]; }
  } catch (e) { fail(e); btn.disabled = false; btn.textContent = "Apply"; }
}

// ---------- camps ----------
function renderCamps() {
  const H = S.lists.camp_headers;
  const f = (c, k, cls, area) => `<label class="${cls}">${esc(H[k])}${area ? `<textarea rows="1" data-camp="${esc(c.camp)}" data-cf="${k}">${esc(c[k])}</textarea>` : `<input type="text" data-camp="${esc(c.camp)}" data-cf="${k}" value="${esc(c[k])}">`}</label>`;
  $("#campList").innerHTML = S.camps.map(c => `<div class="camp${c.status === "new" ? " new" : ""}"><fieldset style="border:0;padding:0;margin:0" ${c._locked ? "disabled" : ""}><div class="g">
      ${f(c, "camp", "c5")}${f(c, "badge", "c2")}${f(c, "aliases", "c5")}
      ${f(c, "theme", "c6", 1)}${f(c, "rule_themes", "c6", 1)}${f(c, "art_setting", "c6", 1)}${f(c, "art_motifs", "c6", 1)}${f(c, "notes", "", 1)}
    </div></fieldset>
    <div class="row"><label class="check"><input type="checkbox" data-camp="${esc(c.camp)}" data-cf="rogue" data-yes="yes" ${/^(yes|y|true|x|1)$/i.test(c.rogue) ? "checked" : ""} ${c._locked ? "disabled" : ""}> Not a real camp (members are Rogues)</label>
      <label class="check"><input type="checkbox" data-camp="${esc(c.camp)}" data-cf="locked" data-yes="yes" ${c._locked ? "checked" : ""}> Locked</label>
      ${c.status === "new" ? `<span class="pill" style="border-color:var(--gold);color:var(--gold)">new, needs a look</span><button class="btn sm" data-reviewed="${esc(c.camp)}">Mark reviewed</button>` : ""}</div>
    <div class="chips">${c._members.map(id => `<button class="chip" data-card="${esc(id)}">${esc(id)} ${esc((card(id) || {}).name || "")}</button>`).join("") || `<span class="muted">No members yet</span>`}</div></div>`).join("")
    || `<div class="empty">No camps yet. They appear when sign-ups are imported.</div>`;
}
async function saveCamp(name, fields, rerender, create) {
  saveState("Saving…");
  try { setState(await api("/api/camp", {name, fields, create})); saveState("Saved ✓", "ok"); if (rerender) renderCamps(); }
  catch (e) { saveState("Not saved", "err"); fail(e); renderCamps(); }
}

// ---------- print ----------
let run = [];
function renderPrint() {
  run = S.run.map(r => Object.assign({}, r));
  drawPrint(S.preflight);
}
function drawPrint(pre) {
  const inRun = new Set(run.map(r => r.id));
  const pool = S.cards.filter(c => c.status !== "withdrawn" && c.status !== "submitted");
  $("#printPool").innerHTML = pool.map(c => {
    const bad = [c.art_file_id ? "" : "no art", c._errors.length ? "has errors" : "", ["approved", "printed", "example"].includes(c.status) ? "" : c.status].filter(Boolean);
    return `<div class="prow${inRun.has(c.card_id) ? " inrun" : ""}"><div><b>${esc(c.name)}</b>${c._full ? " ✦" : ""} <span class="muted">${esc(c.card_id)}</span>
      <div class="s">${bad.length ? `<span class="bad">${esc(bad.join(" · "))}</span>` : "ready"}</div></div>
      <button class="btn sm" data-add="${esc(c.card_id)}" ${inRun.has(c.card_id) ? "disabled" : ""}>Add</button></div>`;
  }).join("") || `<div class="empty">No drafted cards yet.</div>`;
  let slot = 1;
  $("#runList").innerHTML = run.map((r, i) => {
    const c = card(r.id) || {name: "(not in the sheet)"}, from = slot; slot += r.qty;
    return `<div class="rrow" draggable="true" data-i="${i}"><div class="grip" title="Drag to reorder">⋮⋮</div>
      <div class="slot">${String(from).padStart(3, "0")}${r.qty > 1 ? "–" + String(slot - 1).padStart(3, "0") : ""}</div>
      <div><b>${esc(c.name)}</b> <span class="muted">${esc(r.id)}</span></div>
      <input type="number" min="1" max="99" value="${r.qty}" data-qty="${i}" title="Copies">
      <button class="x" data-del="${i}" title="Remove">×</button></div>`;
  }).join("") || `<div class="empty">Add cards from the left.</div>`;
  const n = pre.count;
  $("#runTotals").innerHTML = n ? `<b>${n}</b> card${n === 1 ? "" : "s"} → MakePlayingCards deck size <b>${pre.tier || "too many"}</b>${pre.unused ? ` <span class="muted">(${pre.unused} spare slot${pre.unused === 1 ? "" : "s"}: raise quantities to use them)</span>` : ""}` : "";
  const b = pre.back || {};
  $("#backImg").src = "/back?" + Date.now();
  $("#backInfo").innerHTML = b.size ? `${b.size[0]} × ${b.size[1]} px${b.custom ? "" : " (the website's card back)"}<br>Needs 1644 × 2244 for a sharp print.` : "No back image yet.";
  const fixBtn = e => ({approve: `<button class="btn sm" data-fix="approve" data-id="${esc(e.id)}">Approve</button>`,
    art: `<button class="btn sm" data-card="${esc(e.id)}">Open card</button>`, edit: `<button class="btn sm" data-card="${esc(e.id)}">Open card</button>`,
    remove: `<button class="btn sm" data-fix="remove" data-id="${esc(e.id)}">Remove</button>`}[e.fix] || "");
  $("#preflight").innerHTML = `<ul class="pf">${pre.errors.map(e => `<li class="err"><span>${esc(e.msg)}</span>${fixBtn(e)}</li>`).join("")}${pre.warnings.map(w => `<li><span>${esc(w.msg)}</span></li>`).join("")}${!pre.errors.length && !pre.warnings.length ? `<li class="ok">Everything checks out.</li>` : ""}</ul>`
    + (pre.errors.filter(e => e.fix === "approve").length > 1 ? `<div class="row tight"><button class="btn sm" data-fix="approve-all">Approve all ${pre.errors.filter(e => e.fix === "approve").length} cards</button></div>` : "");
  $("#bExport").disabled = !!pre.errors.length;
  $("#bProof").hidden = !pre.errors.length || !n;
  const x = lastExport;
  $("#exportResult").innerHTML = x ? `<div class="result${x.proof ? " proof" : ""}"><b>${x.proof ? "Proof copy made (not for ordering)" : "Print files ready"}:</b> ${x.count} fronts, the back, a proof sheet and instructions.
    <div class="row"><button class="btn sm pri" data-open="${esc(x.folder)}">Open folder</button><a class="btn sm" href="${esc(x.zip_url)}" download>Download zip</a>
      <a class="btn sm" href="https://www.makeplayingcards.com/design/custom-blank-card.html" target="_blank" rel="noopener">Open MakePlayingCards</a></div>
    <code>${esc(x.folder)}</code>
    <ol><li>Choose <b>${x.tier}</b> cards, 63 × 88 mm.</li><li>Fronts: different images. Upload everything in <code>fronts</code>; the numbers keep them in deck order.</li>
      <li>Back: same image for all. Upload <code>back/card-back.png</code>.</li><li>Compare the site's preview with <code>proof.pdf</code> before paying.</li></ol>
    The full steps are in <code>HOW-TO-ORDER.txt</code> in the folder.</div>` : "";
}
async function saveRun() {
  try { const pre = await api("/api/print/run", {run}); S.run = run.map(r => Object.assign({}, r)); S.preflight = pre; drawPrint(pre); saveState("Saved ✓", "ok"); }
  catch (e) { fail(e); }
}
async function exportRun(proof) {
  const btn = proof ? $("#bProof") : $("#bExport"), was = btn.textContent;
  btn.disabled = true; btn.textContent = "Making files…";
  try { lastExport = await api("/api/print/export", {proof}); toast("Print files made.", "ok"); }
  catch (e) { fail(e); if (e.data && e.data.preflight) S.preflight = e.data.preflight; }
  btn.textContent = was; drawPrint(S.preflight);
}

// ---------- settings ----------
function renderSettings() {
  const order = ["event_line", "set_code", "art_style", "mj_params", "mj_sref", "bleed_in", "responses_sheet_id", "responses_tab"];
  $("#settingsForm").innerHTML = order.map(k => { const h = S.settings_help[k] || {label: k, note: ""};
    return `<label>${esc(h.label)}${k === "art_style" ? `<textarea rows="3" data-set="${k}">${esc(S.settings[k])}</textarea>` : `<input type="text" data-set="${k}" value="${esc(S.settings[k])}">`}<span class="hint">${esc(h.note)}</span></label>`; }).join("");
  $("#dataInfo").innerHTML = S.source === "google"
    ? `Card data lives in the <a href="${esc(S.sheet_url)}" target="_blank" rel="noopener">Playa Court Cards sheet</a>; art and finished cards are in Drive. Every edit here is written to the sheet as you make it, and edits made in the sheet show up after <b>Reload</b>. <b>Back up</b> saves a snapshot of every tab to <code>private/backups</code> on this computer and to Drive › PlayaCourt › Backups.`
    : `Local mode: card data is in <code>private/data/book.json</code> and art in <code>private/data/files</code> on this computer. <b>Back up</b> saves a snapshot to <code>private/backups</code>. To work on the Google Sheet instead, add <code>private/config.toml</code> and <code>private/secrets/</code>, then start the Studio without <code>--local</code>.`;
}

// ---------- events ----------
function init() {
  $("#tabs").addEventListener("click", e => { const b = e.target.closest("button[data-view]"); if (b) show(b.dataset.view); });
  $("#bReload").onclick = async () => { await save(); try { setState(await api("/api/reload", {})); show(view); toast("Reloaded.", "ok"); } catch (e) { fail(e); } };
  $("#bBackup").onclick = async () => { try { const r = await api("/api/backup", {}); toast("Backed up to " + r.saved.join(" and "), "ok"); } catch (e) { fail(e); } };
  ["q", "fStatus", "fFlag"].forEach(id => $("#" + id).addEventListener("input", renderList));

  document.addEventListener("click", e => {
    const t = e.target;
    const row = t.closest(".crow"); if (row) return select(row.dataset.id);
    const go = t.closest("[data-go]"); if (go) return show(go.dataset.go);
    const chip = t.closest("[data-card]"); if (chip) { sel = chip.dataset.card; draft = {}; $("#fStatus").value = ""; $("#q").value = ""; $("#fFlag").value = ""; return show("cards"); }
    const open = t.closest("[data-open]"); if (open) return api("/api/open", {path: open.dataset.open}).catch(fail);
    const kinds = t.closest("[data-kinds]"); if (kinds) return renderKinds(kinds);
    if (t.id === "bCopy") {
      navigator.clipboard.writeText($("#prompt").textContent).then(() => toast("Prompt copied. Paste it into Midjourney.", "ok"), () => toast("Couldn't copy. Select the prompt text and copy it.", "err"));
      return api(`/api/card/${encodeURIComponent(sel)}/prompt`, {}).then(c => { putCard(c); renderList(); }).catch(() => {});
    }
    if (t.id === "bApprove") return edit("status", "approved", true);
    if (t.id === "bResetArt") return applyArt({x: 50, y: 30, z: 1}, true);
    if (t.id === "bApply") return applyImport();
    if (t.dataset.reviewed) return saveCamp(t.dataset.reviewed, {status: "ok"}, true);
    if (t.dataset.add) { run.push({id: t.dataset.add, qty: 1}); return saveRun(); }
    if (t.dataset.del) { run.splice(+t.dataset.del, 1); return saveRun(); }
    if (t.dataset.fix === "remove") { run = run.filter(r => r.id !== t.dataset.id); return saveRun(); }
    if (t.dataset.fix === "approve" || t.dataset.fix === "approve-all") {
      const ids = t.dataset.fix === "approve" ? [t.dataset.id] : S.preflight.errors.filter(x => x.fix === "approve").map(x => x.id);
      return api("/api/approve", {ids}).then(s => { setState(s); renderPrint(); toast("Approved.", "ok"); }).catch(fail);
    }
    if (t.matches("dialog [data-close]")) t.closest("dialog").close();
  });

  // card form
  $("#detail").addEventListener("input", e => {
    const t = e.target, k = t.dataset.f;
    if (t.id === "zoom") { const f = focusNow(); f.z = +t.value; return applyArt(f, true); }
    if (t.id === "cSafe") { $("#safe").hidden = !t.checked; return; }
    if (!k) return;
    if (t.type === "checkbox") return edit(k, t.checked ? t.dataset.yes : "", true);
    edit(k, t.value, t.tagName === "SELECT");
  });
  $("#detail").addEventListener("change", e => { if (e.target.id === "fArt") { uploadArt(e.target.files[0]); e.target.value = ""; } });
  ["dragenter", "dragover"].forEach(ev => document.addEventListener(ev, e => { const p = e.target.closest && e.target.closest("#prev"); if (p && e.dataTransfer && [...e.dataTransfer.types].includes("Files")) { e.preventDefault(); p.classList.add("drop"); } }));
  ["dragleave", "drop"].forEach(ev => document.addEventListener(ev, e => {
    const p = $("#prev"); if (!p) return;
    if (ev === "drop" && e.target.closest && e.target.closest("#prev")) { e.preventDefault(); uploadArt(e.dataTransfer.files[0]); }
    if (ev === "drop" || !p.contains(e.relatedTarget)) p.classList.remove("drop");
  }));
  document.addEventListener("paste", e => {
    if (view !== "cards" || !sel) return;
    const img = [...(e.clipboardData ? e.clipboardData.files : [])].find(f => /^image\//.test(f.type));
    if (img) { e.preventDefault(); uploadArt(img); }
  });
  initPan();

  // import
  $("#bCheckDrive").onclick = () => checkImport("");
  $("#bPasteToggle").onclick = () => { $("#pasteBox").hidden = !$("#pasteBox").hidden; };
  $("#bPasteGo").onclick = () => checkImport($("#pasteText").value);
  $("#fCsv").onchange = e => { const f = e.target.files[0]; if (f) f.text().then(checkImport); e.target.value = ""; };
  $("#importResult").addEventListener("change", e => {
    const t = e.target;
    if (t.id === "cShowDone") return renderImport();
    const d = decisions[t.dataset.k]; if (!d) return;
    if (t.dataset.d === "campKind") {
      const en = importRes.entries.find(x => x.key === t.dataset.k), p = en.proposal.camp;
      d.camp = t.value === p.kind ? Object.assign({}, p) : t.value === "rogue" ? {kind: "rogue", camp: "", badge: ""} : {kind: "new", camp: en.form.camp_raw, badge: p.kind === "new" ? p.badge : ""};
    } else d[t.dataset.d] = t.value;
    renderImport();
  });

  // camps
  $("#campList").addEventListener("change", e => {
    const t = e.target; if (!t.dataset.cf) return;
    const v = t.type === "checkbox" ? (t.checked ? t.dataset.yes : "") : t.value;
    saveCamp(t.dataset.camp, {[t.dataset.cf]: v}, t.type === "checkbox" || t.dataset.cf === "camp");
  });
  $("#bNewCamp").onclick = () => { const n = prompt("Camp name, as it should print on cards:"); if (n && n.trim()) saveCamp(n.trim(), {}, true, true); };

  // print
  $("#runList").addEventListener("change", e => { const i = e.target.dataset.qty; if (i !== undefined) { run[+i].qty = Math.min(99, Math.max(1, parseInt(e.target.value, 10) || 1)); saveRun(); } });
  let dragI = null;
  $("#runList").addEventListener("dragstart", e => { const r = e.target.closest(".rrow"); if (r) { dragI = +r.dataset.i; r.classList.add("dragging"); e.dataTransfer.effectAllowed = "move"; } });
  $("#runList").addEventListener("dragover", e => { const r = e.target.closest(".rrow"); if (r && dragI !== null) { e.preventDefault(); $$(".rrow.over").forEach(x => x.classList.remove("over")); r.classList.add("over"); } });
  $("#runList").addEventListener("drop", e => { const r = e.target.closest(".rrow"); if (r && dragI !== null) { e.preventDefault(); const to = +r.dataset.i, [m] = run.splice(dragI, 1); run.splice(to, 0, m); dragI = null; saveRun(); } });
  $("#runList").addEventListener("dragend", () => { dragI = null; $$(".rrow").forEach(x => x.classList.remove("dragging", "over")); });
  $("#bAddApproved").onclick = () => { const have = new Set(run.map(r => r.id)); S.cards.filter(c => ["approved", "printed"].includes(c.status) && !have.has(c.card_id)).forEach(c => run.push({id: c.card_id, qty: 1})); saveRun(); };
  $("#bClearRun").onclick = () => { if (run.length && confirm("Remove every card from the print run?")) { run = []; saveRun(); } };
  $("#bExport").onclick = () => exportRun(false);
  $("#bProof").onclick = () => exportRun(true);
  $("#fBack").onchange = async e => { const f = e.target.files[0]; e.target.value = ""; if (!f) return; try { setState(await api("/api/print/back", undefined, {data: f, name: f.name})); renderPrint(); toast("Card back changed.", "ok"); } catch (x) { fail(x); } };

  // settings
  $("#settingsForm").addEventListener("change", async e => { const k = e.target.dataset.set; if (!k) return; saveState("Saving…"); try { setState(await api("/api/settings", {fields: {[k]: e.target.value}})); saveState("Saved ✓", "ok"); } catch (x) { saveState("Not saved", "err"); fail(x); } });

  // ultra rares
  $("#bUltra").onclick = () => {
    $("#uFrom").innerHTML = `<option value="">A new name (not an existing card)</option>` + S.cards.filter(c => !c._full && c.status !== "withdrawn").map(c => `<option value="${esc(c.card_id)}"${c.card_id === sel ? " selected" : ""}>${esc(c.card_id)} ${esc(c.name)}</option>`).join("");
    $("#uClass").innerHTML = opts(S.lists.classes, "King");
    $("#uNew").hidden = !!$("#uFrom").value; $("#dlgUltra").showModal();
  };
  $("#uFrom").onchange = e => { $("#uNew").hidden = !!e.target.value; };
  $("#bUltraGo").onclick = async () => {
    const editions = $$("#dlgUltra input[type=checkbox]:checked").map(x => x.value);
    if (!editions.length) return toast("Tick at least one kind.", "err");
    try {
      const out = await api("/api/ultra", {from: $("#uFrom").value, name: $("#uName").value, class: $("#uClass").value, editions});
      setState(out.state); $("#dlgUltra").close(); sel = out.made[0]; draft = {}; $("#fFlag").value = ""; show("cards");
      toast(`Made ${out.made.join(", ")}.`, "ok");
    } catch (e) { fail(e); }
  };
  window.addEventListener("beforeunload", e => { if (Object.keys(draft).length || saving) { flushSave(); e.preventDefault(); e.returnValue = ""; } });
}

(async function start() {
  init();
  try {
    setState(await api("/api/state"));
    try { view = localStorage.getItem("pc-view") || "cards"; sel = localStorage.getItem("pc-sel"); } catch (e) {}
    if (!["import", "cards", "camps", "print", "settings"].includes(view)) view = "cards";
    if (!card(sel)) sel = S.cards.length ? S.cards[0].card_id : null;
    show(view);
  } catch (e) { document.querySelector("main").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
})();
