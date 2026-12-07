// Compare tab › Criteria: what the AI judges grade (prompts/evaluation.yaml) and who the judges are
// (config/judge.yaml), from /api/judge-criteria. Also the department labels used by the whole Compare tab.
import { state } from "../state.js";
import { $, api, esc } from "../core.js";

export const DEP = d => state.crit?.departements?.[d]?.label || d;

const HARNESS_TXT = {
  required: T("Runs tools before grading"),
  optional: T("May run tools"),
  none: T("Reads the text only"),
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
  renderJudgeCriteria(d);
}

const critRow = c =>
  `<div class="jc-crit"><b>${esc(c.label)}</b><code>${esc(c.id)}</code><p>${esc(c.description)}</p></div>`;

function renderJudgeCriteria(d) {
  $("#jc-judges").innerHTML =
    `<h3 class="jc-h">${T("The judges")}</h3><div class="jc-judges">` +
    d.judges
      .map(
        j =>
          `<div class="jc-judge"><b>${esc(j.label)}</b>${j.id === d.default ? `<span class="itag">${T("default")}</span>` : ""}` +
          `<span class="dim">${T`Never grades its own family: ${j.families.join(", ")}`}</span></div>`
      )
      .join("") +
    `</div><p class="hint">${T("A judge is never a model family under test and is stronger than the models it grades. Each grade costs tokens on Scaleway (Paris).")}</p>`;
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
                ? `<div class="jc-tools"><b>${T("Tools the judge runs")}</b><ul>${p.tools.map(t => `<li>${esc(t)}</li>`).join("")}</ul></div>`
                : "") +
              `</details>`
          )
          .join("")
    )
    .join("");
}
