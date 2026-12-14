// Compare tab › Criteria: what the AI judges grade (prompts/evaluation.yaml) and who the judges are
// (config/judge.yaml), from /api/judge-criteria. Also the department labels used by the whole Compare tab.
import { state } from "../state.js";
import { $, $$, api, esc } from "../core.js";
import { bindNoteBoxes, loadNotes, noteBox } from "../ui/notes.js";

export const DEP = d => state.crit?.departements?.[d]?.label || d;

let jcData = null, // last /api/judge-criteria answer
  jcNotes = []; // team notes on the judges (/api/notes, scope "judge")

const HARNESS_TXT = {
  required: T("Runs tools before grading"),
  optional: T("May run tools"),
  none: T("Reads the text only"),
  app: T("Reads the report of the app"),
};

export async function loadCriteria() {
  try {
    state.crit = await api("/api/criteria");
  } catch {} // department labels only: the ids are shown instead
  let d;
  try {
    d = await api("/api/judge-criteria");
  } catch (e) {
    $("#jc-common").innerHTML = `<p class="msg">${esc(e.message)}</p>`;
    return;
  }
  try {
    jcNotes = (await loadNotes("judge")).notes || [];
  } catch {
    jcNotes = []; // comments unavailable: the page still shows who the judges are
  }
  jcData = d;
  renderJudgeCriteria(d, jcNotes);
}

// Severity: weighs the score (critical 3, major 2, minor 1); a score of 2 or less on a critical or major criterion fails.
const SEVERITY_TXT = { critical: T("critical"), major: T("major"), minor: T("minor") };
const critRow = c =>
  `<div class="jc-crit"><b>${esc(c.label)}</b><code>${esc(c.id)}</code>` +
  `${c.severity ? `<code title="${T("Severity: weighs the score (critical 3, major 2, minor 1); a score of 2 or less on a critical or major criterion fails the answer")}">${SEVERITY_TXT[c.severity] || esc(c.severity)}</code>` : ""}` +
  `<p>${esc(c.description)}</p></div>`;

function renderJudgeCriteria(d, notes) {
  const count = id => notes.filter(n => n.scope === "judge" && n.target === id && n.comment).length,
    // Keep a note block open after a save (the section is drawn again to show the new note).
    open = new Set(
      $$("#jc-judges .note-box").filter(b => b.closest("details").open).map(b => b.dataset.noteTarget)
    );
  $("#jc-judges").innerHTML =
    `<h3 class="jc-h">${T("The judges")}</h3><div class="jc-judges">` +
    d.judges
      .map(
        j =>
          `<div class="jc-judge"><b>${esc(j.label)}</b>${j.id === d.default ? `<span class="itag">${T("default")}</span>` : ""}` +
          `<span class="dim">${T`Never grades its own family: ${j.families.join(", ")}`}</span>` +
          `<details class="jc-note"${open.has(j.id) ? " open" : ""}><summary>${T("Team notes")}${count(j.id) ? ` · ${count(j.id)}` : ""}</summary>` +
          noteBox("judge", j.id, notes, {
            title: false,
            placeholder: T("What is good or wrong with this judge? Everyone in the team sees it."),
          }) +
          `</details></div>`
      )
      .join("") +
    `</div><p class="hint">${T("A judge is never a model family under test and is stronger than the models it grades. Each grade costs tokens on Scaleway (Paris).")}</p>`;
  bindNoteBoxes($("#jc-judges"), async () => {
    try {
      jcNotes = (await loadNotes("judge")).notes || [];
    } catch {}
    if (jcData) renderJudgeCriteria(jcData, jcNotes);
  });
  $("#jc-common").innerHTML = d.common.map(critRow).join("");
  $("#jc-meta").textContent = T`${d.prompts.length} prompts, grouped by department. Open one to see what the judge checks on top of the common criteria.`;
  const byDom = {};
  for (const p of d.prompts) (byDom[p.domain] ||= []).push(p);
  $("#jc-prompts").innerHTML = Object.entries(byDom)
    .map(
      ([dom, ps]) =>
        `<h3 class="jc-h">${esc(DEP(dom))} <span class="dim">${ps.length}</span></h3>` +
        ps
          .map(
            p =>
              `<details class="jc-prompt"><summary><b>${esc(p.title)}</b><span class="dim">${T`${p.criteria.length} criteria`} · ${HARNESS_TXT[p.harness] || esc(p.harness)}</span></summary>` +
              p.criteria.map(critRow).join("") +
              (p.tools.length
                ? `<div class="jc-tools"><b>${p.harness === "app" ? T("Checks the app runs") : T("Tools the judge runs")}</b><ul>${p.tools.map(t => `<li>${esc(t)}</li>`).join("")}</ul></div>`
                : "") +
              `</details>`
          )
          .join("")
    )
    .join("");
}
