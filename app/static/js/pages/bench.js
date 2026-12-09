// Benchmark tab: context and prompts of the current benchmark version, by department.
import { $, $$, api, esc } from "../core.js";
import { checkText } from "../render.js";

let bench = null,
  benchDept = "";
const BM_DEPT = {
  engineering: T("Engineering"),
  marketing: T("Marketing"),
  legal: T("Legal"),
  finance: T("Finance"),
  operations: T("Operations"),
  product: T("Product"),
  sales: T("Sales"),
  support: T("Support"),
};
const bmAuto = p => p.checks.filter(c => !("table_rows_info" in c)).length; // informative check: not counted
const bmTitle = id => (bench.prompts.find(p => p.id === id) || {}).title || id;

export async function loadBench() {
  try {
    bench = bench || (await api("/api/benchmark"));
  } catch (e) {
    $("#bm-prompts").innerHTML = `<div class="panel empty"><p>${esc(e.message)}</p></div>`;
    return;
  }
  const ps = bench.prompts,
    depts = [...new Set(ps.map(p => p.domain))];
  const chained = ps.filter(p => p.depends_on).length,
    techs = new Set(ps.map(p => p.technique).filter(Boolean)).size;
  $("#bm-kpis").innerHTML = [
    [T("Prompts"), ps.length, `v${bench.version}`],
    [T("Departments"), depts.length, T("one filter each below")],
    [T("Prompting techniques"), techs, T("zero-shot to tree of thoughts")],
    [T("Chained prompts"), chained, T("reuse the previous answer")],
  ]
    .map(
      ([k, v, s]) =>
        `<div class="kpi"><p class="k">${esc(k)}</p><p class="v">${esc(String(v))}</p><p class="s">${esc(s)}</p></div>`
    )
    .join("");
  $("#bm-meta").innerHTML =
    T`Version <code class="bm-ver">v${esc(bench.version)}</code> · ${ps.filter(bmAuto).length} of ${ps.length} with automatic checks · source: <code>prompts/benchmark.yaml</code>, <code>prompts/evaluation.yaml</code>`;
  $("#bm-filter").innerHTML = [
    ["", T("All"), ps.length],
    ...depts.map(d => [d, BM_DEPT[d] || d, ps.filter(p => p.domain === d).length]),
  ]
    .map(
      ([d, l, n]) =>
        `<button type="button" role="tab" data-dept="${esc(d)}">${esc(l)} <span class="num">${n}</span></button>`
    )
    .join("");
  $$("#bm-filter [data-dept]").forEach(
    b =>
      (b.onclick = () => {
        benchDept = b.dataset.dept;
        renderBench();
      })
  );
  $("#bm-context").textContent = bench.context;
  renderBench();
}

function renderBench() {
  const ps = bench.prompts.filter(p => !benchDept || p.domain === benchDept);
  $$("#bm-filter [data-dept]").forEach(b => {
    const on = b.dataset.dept === benchDept;
    b.classList.toggle("on", on);
    b.setAttribute("aria-selected", on);
  });
  $("#bm-table").innerHTML =
    `<thead><tr><th>${T("Prompt")}</th><th>${T("Department")}</th><th>${T("Technique")}</th><th>${T("Uses the answer of")}</th>` +
    `<th class="n">${T("Checks")}</th><th class="n">${T("Judge criteria")}</th></tr></thead><tbody>` +
    ps
      .map(
        p =>
          `<tr class="click" data-bm="${esc(p.id)}" tabindex="0"><td><b>${esc(p.title)}</b><span class="bm-id">${esc(p.id)}</span></td>` +
          `<td><span class="tag">${esc(BM_DEPT[p.domain] || p.domain)}</span></td><td>${esc(p.technique || "–")}</td>` +
          `<td>${p.depends_on ? `<span class="bm-chain">${esc(bmTitle(p.depends_on))}</span>` : '<span class="mut">–</span>'}</td>` +
          `<td class="num">${bmAuto(p) || "–"}</td><td class="num">${(p.judge_criteria || []).length || "–"}</td></tr>`
      )
      .join("") +
    `</tbody>`;
  $$("#bm-table tr.click").forEach(tr => {
    const go = () => {
      const el = document.getElementById("bm-" + tr.dataset.bm);
      el.open = true;
      el.scrollIntoView({ behavior: "smooth" });
    };
    tr.onclick = go;
    tr.onkeydown = e => {
      if (e.key === "Enter") go();
    };
  });
  // Prompt cards, grouped by department.
  const groups = [...new Set(ps.map(p => p.domain))];
  $("#bm-prompts").innerHTML = groups
    .map(
      d =>
        `<h2 class="bm-group">${esc(BM_DEPT[d] || d)}</h2>` +
        ps
          .filter(p => p.domain === d)
          .map(bmCard)
          .join("")
    )
    .join("");
}

function bmCard(p) {
  const checks = (list, none) =>
    list.length
      ? `<ul class="bm-checks">${list.map(c => `<li>${esc(checkText(c))}</li>`).join("")}</ul>`
      : `<p class="bm-none">${none}</p>`;
  const judge = p.judge_prompt
    ? `<details class="bm-judge"><summary>${T`AI judge prompt · ${p.judge_criteria.length} criteria`}</summary>
      <p class="bm-line"><b>${T("Harness:")}</b> ${p.judge_harness === "none" ? T("not needed (text only)") : p.judge_harness === "app" ? T("not needed: the app inspects the page and the judge reads its report") : esc(p.judge_harness_name) + " (" + esc(T(p.judge_harness)) + ")"}</p>
      ${p.judge_tools.length ? `<ul class="bm-checks">${p.judge_tools.map(t => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}
      <ol class="bm-criteria">${p.judge_criteria.map(c => `<li><b>${esc(c.label)}</b> <span class="bm-id">${esc(c.id)}</span>${c.scope === "common" ? ` <span class="mut">· ${T("common")}</span>` : ""}<br><span class="mut">${esc(c.description)}</span></li>`).join("")}</ol>
      <pre>${esc(p.judge_prompt)}</pre></details>`
    : `<p class="bm-none">${T("No AI judge prompt yet.")}</p>`;
  return `<details class="panel bm-prompt" id="bm-${esc(p.id)}"><summary>
      <div><h3>${esc(p.title)}</h3><p class="bm-tags"><span class="tag">${esc(BM_DEPT[p.domain] || p.domain)}</span>${p.technique ? `<span class="tag bm-tech">${esc(p.technique)}</span>` : ""}<code>${esc(p.id)}</code></p></div>
      <span class="bm-count num">${T`${bmAuto(p)} checks · ${(p.judge_criteria || []).length} criteria`}</span></summary>
    ${p.depends_on ? T`<p class="bm-chain-note">Chained prompt: <code>{{previous_output}}</code> is replaced by the answer of the same model, harness and repetition to <b>${esc(bmTitle(p.depends_on))}</b> (<code>${esc(p.depends_on)}</code>). That prompt is added to the campaign automatically and runs first.</p>` : ""}
    <pre>${esc(p.prompt.trim())}</pre>
    <p class="bm-label">${T("Automatic checks")}</p>${checks(p.checks, T("None: scored by hand or by the AI judge."))}
    ${
      p.harness_checks
        ? `<p class="bm-label">${T("With a harness (replace the checks above)")}</p>` +
          checks(p.harness_checks, T("None."))
        : `<p class="bm-hint">${T("With a harness: same checks; if they fail on the answer, they are retried on the files produced.")}</p>`
    }
    ${judge}</details>`;
}
