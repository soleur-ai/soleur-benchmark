// Comments tab: every team comment left on an answer (Compare › Answers), a model or an AI judge (team notes).
// Read-only page: comments are written in Compare, from this PC and the team files shared on GitHub.
import { state } from "../state.js";
import { $, $$, api, esc, mname } from "../core.js";
import { DSHORT } from "./compare.js";
import { FEEDBACK, openAnswers } from "./compare-simple.js";
import { loadNotes } from "../ui/notes.js";
import { show } from "../ui/router.js";

let all = [],
  judgeNames = new Map(),
  kindFilter = "";

const fold = s =>
  String(s ?? "")
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");
const promptOf = id => (state.cat?.prompts || []).find(p => p.id === id) || {};
const modelLabel = id => {
  const m = (state.cat?.models || []).find(x => x.id === id);
  // A model hidden on this PC (online model without its API key here) still has a name in model_labels.
  const label = m?.label || state.cat?.model_labels?.[id];
  return label ? short(label) : mname(id);
};
const harnessLabel = id =>
  id === "direct" ? T("no harness") : ((state.cat?.harnesses || []).find(h => h.id === id) || { label: id }).label;
const short = s => String(s).replace(/\s*\(.*\)\s*$/, "");
const judgeName = id => short(judgeNames.get(id) || id);
const when = at => {
  const d = at ? new Date(at) : null;
  const lang = document.documentElement.lang || undefined;
  return d && !isNaN(d) ? d.toLocaleDateString(lang, { dateStyle: "medium" }) : "";
};

const kindLabel = r => (r.kind === "model" ? T("Model") : r.kind === "judge" ? T("AI judge") : "");
const subject = r =>
  r.kind === "model" ? modelLabel(r.target) : r.kind === "judge" ? judgeName(r.target) : promptOf(r.prompt_id).title || r.prompt_id;

// Dropdown of one filter, keeping the previous choice when it is still available.
function fill(select, options, allLabel) {
  const cur = select.value;
  select.innerHTML =
    `<option value="">${esc(allLabel)}</option>` +
    options.map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join("");
  if ([...select.options].some(o => o.value === cur)) select.value = cur;
}

function fillFilters() {
  const authors = [...new Set(all.map(r => r.author))].sort((a, b) => a.localeCompare(b));
  fill(
    $("#cm-author"),
    authors.map(a => [a, a]),
    T("All authors")
  );
  // Prompts of the benchmark in their usual order, then prompts that no longer exist in the catalog.
  const ids = new Set(all.filter(r => r.kind === "answer").map(r => r.prompt_id));
  const known = (state.cat?.prompts || []).filter(p => ids.has(p.id));
  const titles = Object.fromEntries(known.map(p => [p.id, p.title || p.id]));
  ids.forEach(id => {
    if (!titles[id]) titles[id] = id;
  });
  fill(
    $("#cm-prompt"),
    Object.keys(titles).map(id => [id, titles[id]]),
    T("All prompts")
  );
}

const card = r => {
  const p = r.kind === "answer" ? promptOf(r.prompt_id) : {};
  return (
    `<article class="cm-card">` +
    `<div class="cm-head"><b class="cm-who">${esc(r.author)}</b>` +
    `<span class="cm-date">${esc(when(r.updated_at))}</span>` +
    (r.kind === "answer" ? "" : `<span class="tag">${esc(kindLabel(r))}</span>`) +
    `</div>` +
    `<p class="cm-text">${esc(r.comment)}</p>` +
    `<div class="cm-foot">` +
    (r.kind === "answer"
      ? `<span class="cm-prompt"><b>${esc(p.title || r.prompt_id)}</b>` +
        (p.domain ? `<span class="tag">${esc(DSHORT[p.domain] || p.domain)}</span>` : "") +
        `</span>` +
        `<span class="cm-cfg">${esc(modelLabel(r.model))} · ${esc(harnessLabel(r.harness))}</span>`
      : `<span class="cm-prompt"><b>${esc(subject(r))}</b></span>` +
        (r.kind === "judge" && r.target !== subject(r) ? `<span class="cm-cfg">${esc(r.target)}</span>` : "")) +
    `<span class="cm-pc" title="${esc(r.kind === "answer" ? T("Machine that ran the answer") : T("Machine that wrote the note"))}">${esc(r.pc)}</span>` +
    (r.kind === "answer"
      ? `<button type="button" class="link-btn cm-open" data-ans="${esc(r.prompt_id)}" data-model="${esc(r.model)}" data-harness="${esc(r.harness)}">${T("Show answers →")}</button>`
      : "") +
    `</div></article>`
  );
};

const searchText = r => {
  const parts = [r.comment, r.author, r.pc, kindLabel(r)];
  if (r.kind === "answer") {
    const p = promptOf(r.prompt_id);
    parts.push(p.title, r.prompt_id, modelLabel(r.model), harnessLabel(r.harness));
  } else {
    parts.push(subject(r), r.target);
  }
  return fold(parts.join(" "));
};

function clearFilters() {
  $("#cm-search").value = "";
  $("#cm-author").value = "";
  $("#cm-prompt").value = "";
  kindFilter = "";
  $$("#cm-kind button").forEach(b => b.setAttribute("aria-pressed", String(!b.dataset.kind)));
  render();
}

function render() {
  const q = fold($("#cm-search").value.trim());
  const author = $("#cm-author").value;
  const pid = $("#cm-prompt").value;
  const rows = all.filter(r => {
    if (kindFilter && r.kind !== kindFilter) return false;
    if (author && r.author !== author) return false;
    if (pid && r.prompt_id !== pid) return false;
    return !q || searchText(r).includes(q);
  });
  $("#cm-reset").classList.toggle("hide", !q && !author && !pid && !kindFilter);
  const people = new Set(rows.map(r => r.author)).size;
  $("#cm-meta").textContent = rows.length ? T`${rows.length} comment(s) from ${people} person(s).` : "";
  $("#cm-msg").textContent = "";
  $("#cm-list").innerHTML = rows.length
    ? rows.map(card).join("")
    : `<div class="empty">` +
      `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">` +
      `<path d="M21 15a2 2 0 0 1-2 2H8l-4 4V5a2 2 0 0 1 2-2h13a2 2 0 0 1 2 2z"/>` +
      `<path d="M8 8h8M8 12h5"/>` +
      `</svg>` +
      `<p>${all.length ? T("No comment matches these filters.") : T("No comment yet. Write one under an answer in Compare › Answers, or add a note on a model or a judge in Compare.")}</p>` +
      (all.length
        ? `<button class="sec" type="button" data-clear="1">${T("Reset filters")}</button>`
        : `<button class="sec" type="button" data-go="compare">${T("Open Compare")}</button>`) +
      `</div>`;
  $$("#cm-list [data-ans]").forEach(
    b =>
      (b.onclick = () => {
        show("compare");
        openAnswers(b.dataset.ans, b.dataset.model, b.dataset.harness);
      })
  );
  // "Reset filters" inside the empty state: clear the fields, then draw again.
  $$("#cm-list [data-clear]").forEach(b => (b.onclick = clearFilters));
}

export async function loadComments() {
  let d, nt, jc;
  try {
    [d, nt, jc] = await Promise.all([
      api("/api/reviews"),
      loadNotes().catch(() => ({ notes: [] })),
      api("/api/judge").catch(() => ({ judges: [] })),
    ]);
  } catch (e) {
    $("#cm-msg").textContent = e.message;
    return;
  }
  judgeNames = new Map((jc.judges || []).map(j => [j.id, j.label || j.id]));
  const answers = (d.reviews || [])
    .filter(r => r.criterion === FEEDBACK && r.comment && r.comment.trim())
    .map(r => ({ ...r, kind: "answer" }));
  const notes = (nt.notes || [])
    .filter(n => n.comment && n.comment.trim())
    .map(n => ({ ...n, kind: n.scope }));
  all = [...answers, ...notes].sort((a, b) =>
    String(b.updated_at || "").localeCompare(String(a.updated_at || ""))
  );
  fillFilters();
  render();
}

// Runs once, from main.js, when every module is loaded: event bindings of this file.
export function initComments() {
  $("#cm-search").addEventListener("input", render);
  $("#cm-author").onchange = render;
  $("#cm-prompt").onchange = render;
  $$("#cm-kind button").forEach(
    b =>
      (b.onclick = () => {
        kindFilter = b.dataset.kind || "";
        $$("#cm-kind button").forEach(x => x.setAttribute("aria-pressed", String(x === b)));
        render();
      })
  );
  $("#cm-reset").onclick = clearFilters;
}
