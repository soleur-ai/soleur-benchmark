// Compare tab: the Leaderboard (every model ranked on the AI judge grades, one common base) and the judge
// analyses of the Analysis tab (per judge, departments, criteria, hardest prompts, quality vs cost).
// The numbers come from /api/leaderboard (app/api/leaderboard.py explains how a score is computed).
import { state } from "../state.js";
import { $, $$, api, drawerFocus, drawerRestore, esc, mname, nf } from "../core.js";
import { brandLogo, familyLogo } from "../ui/logos.js";
import { FEEDBACK, openAnswers } from "./compare-simple.js";
import { DEP } from "./criteria.js";

let lb = null, // last answer of /api/leaderboard
  lbJudge = ""; // "" = the server's default (the judge with the most grades), "all" = every judge mixed

const CRIT_SHORT = {
  instruction_following: T("Instructions"),
  factual_accuracy: T("Facts"),
  language_quality: T("Language"),
  usability: T("Usable as is"),
};
const critShort = c => CRIT_SHORT[c.id] || c.label;
const judgeShort = l => String(l || "").replace(/\s*\(.*\)\s*$/, "");
const ranked = es => es.filter(e => e.score != null);
// Score 1-5 -> heat class (colors in compare.css, from tokens.css)
const heat = v => (v == null ? "x" : v >= 4.5 ? "s5" : v >= 4 ? "s4" : v >= 3.5 ? "s3" : v >= 3 ? "s2" : "s1");
const heatCell = (v, best) =>
  `<td class="num hc ${heat(v)}${best ? " top" : ""}">${v == null ? "—" : nf(v, 2)}</td>`;
// Bars: width set after rendering (never style="…" in the HTML), from data-w = percent.
const bar = pctv => `<span class="lb-bar"><i data-w="${Math.max(0, Math.min(100, pctv))}"></i></span>`;
function sizeBars(root) {
  $$(root + " [data-w]").forEach(i => (i.style.width = i.dataset.w + "%"));
}
const scoreBar = v => bar(((v - 1) / 4) * 100); // 1 -> 0 %, 5 -> 100 %

function modelCell(e) {
  const tags =
    (e.harness !== "direct" ? `<span class="itag">${esc(e.harness)}</span>` : "") +
    (e.provisional ? `<span class="badge warn" title="${T("Graded on less than half of the prompts")}">${T("provisional")}</span>` : "");
  return (
    `<div class="lb-model">${brandLogo(e.maker || mname(e.model), familyLogo(e.model), true)}<div><b>${esc(mname(e.model))}</b>${tags}` +
    `<span class="dim">${e.local ? esc(e.machines.join(", ")) : T("Cloud API")}</span></div></div>`
  );
}
const costTxt = e =>
  e.local
    ? T("local")
    : e.cost_usd == null
      ? `<span title="${T("Price not published by the provider")}">?</span>`
      : "$" + nf(e.cost_usd, 4);
const durTxt = s => (s == null ? "–" : s >= 60 ? nf(s / 60, 1) + " min" : nf(s, 0) + " s");

// ---------- Load ----------
export async function loadBoard() {
  const q = new URLSearchParams();
  if (lbJudge) q.set("judge", lbJudge);
  if ($("#lb-common").checked) q.set("common", "1");
  try {
    lb = await api("/api/leaderboard?" + q);
  } catch (e) {
    $("#lb-table").innerHTML = `<tbody><tr><td class="msg">${esc(e.message)}</td></tr></tbody>`;
    return;
  }
  renderBoard();
  renderAnalysis();
}

// ---------- Leaderboard ----------
function renderJudgeSeg() {
  const opts = [...lb.judges.map(j => [j.id, `${judgeShort(j.label)} · ${j.graded}`])];
  if (lb.judges.length > 1) opts.push(["all", T("All judges (mixed)")]);
  $("#lb-judge").innerHTML = opts
    .map(([v, l]) => `<button type="button" data-o="${esc(v)}" aria-pressed="${v === lb.judge}">${esc(l)}</button>`)
    .join("");
  $$("#lb-judge button").forEach(
    b =>
      (b.onclick = () => {
        lbJudge = b.dataset.o;
        loadBoard();
      })
  );
  $("#lb-judge").classList.toggle("hide", !lb.judges.length);
}

function renderBoard() {
  renderJudgeSeg();
  const es = lb.entries,
    rs = ranked(es),
    jl = lb.judge === "all" ? T("all judges") : judgeShort((lb.judges.find(j => j.id === lb.judge) || {}).label);
  $("#lb-meta").textContent = lb.common
    ? T`${rs.length} models · ${lb.common_prompts} prompts answered by every model · graded by ${jl}`
    : T`${rs.length} models · ${lb.graded} of ${lb.answers} answers graded · ${lb.prompts_total} prompts · graded by ${jl}`;
  $("#lb-mixed").classList.toggle("hide", lb.judge !== "all");
  $("#lb-mixed").textContent = T(
    "Mixed judges: two judges do not grade alike, and they did not grade the same models. Rank on one judge to compare models fairly."
  );
  if (!rs.length) {
    $("#lb-table").innerHTML =
      `<tbody><tr><td><div class="empty"><p>${T("No answer graded by an AI judge yet with the current prompts. Run a campaign with an AI judge, or grade one from History.")}</p>` +
      `<button class="sec" type="button" data-go="new">${T("New campaign")}</button></div></td></tr></tbody>`;
    return;
  }
  const crit = lb.criteria;
  const best = Object.fromEntries(crit.map(c => [c.id, Math.max(...rs.map(e => e.criteria[c.id] ?? 0))]));
  $("#lb-table").innerHTML =
    `<thead><tr><th class="num">#</th><th>${T("Model")}</th><th>${T("Score /5")}</th><th>${T("Verdicts")}</th>` +
    crit.map(c => `<th class="num" title="${esc(c.label)}">${esc(critShort(c))}</th>`).join("") +
    `<th class="num" title="${T("Prompts graded / prompts of the benchmark")}">${T("Prompts")}</th>` +
    `<th class="num" title="${T("Median duration of one answer")}">${T("Time")}</th><th class="num">${T("Cost / answer")}</th></tr></thead><tbody>` +
    es
      .map(e => {
        const v = e.verdicts,
          n = v.pass + v.partial + v.fail || 1;
        return (
          `<tr class="click${e.score == null ? " lb-none" : ""}" tabindex="0" data-i="${es.indexOf(e)}" title="${T("Open the details")}"><td class="num lb-rank">${e.rank ?? "–"}</td><td>${modelCell(e)}</td>` +
          (e.score == null
            ? `<td colspan="2" class="mut">${T("not graded by this judge")}</td>`
            : `<td class="lb-score"><b>${nf(e.score, 2)}</b>${e.margin != null ? `<span class="dim"> ±${nf(e.margin, 2)}</span>` : ""}${scoreBar(e.score)}</td>` +
              `<td class="lb-verd" title="${T`${v.pass} pass · ${v.partial} partial · ${v.fail} fail`}">` +
              `<span class="vbar"><i class="ok" data-w="${(100 * v.pass) / n}"></i><i class="warn" data-w="${(100 * v.partial) / n}"></i><i class="err" data-w="${(100 * v.fail) / n}"></i></span>` +
              `<span class="dim">${v.pass} · ${v.partial} · ${v.fail}</span></td>`) +
          crit.map(c => heatCell(e.criteria[c.id], e.criteria[c.id] != null && e.criteria[c.id] === best[c.id])).join("") +
          `<td class="num">${e.prompts}/${lb.common ? lb.common_prompts : lb.prompts_total}</td>` +
          `<td class="num">${durTxt(e.latency_s)}</td><td class="num">${costTxt(e)}</td></tr>`
        );
      })
      .join("") +
    "</tbody>";
  sizeBars("#lb-table");
  $$("#lb-table tr[data-i]").forEach(tr => {
    const go = () => openDetails(lb.entries[+tr.dataset.i]);
    tr.onclick = go;
    tr.onkeydown = ev => {
      if (ev.key === "Enter") go();
    };
  });
  renderPodium(rs);
}

// ---------- Exports ----------
function boardRows() {
  const crit = lb.criteria;
  const head = ["Rank", "Model", "Harness", "Score /5", "±", "Pass", "Partial", "Fail", ...crit.map(c => c.label), "Prompts", "Median s", "Cost $/answer", "Provisional"];
  const rows = ranked(lb.entries).map(e => [
    e.rank, mname(e.model), e.harness, e.score, e.margin ?? "", e.verdicts.pass, e.verdicts.partial, e.verdicts.fail,
    ...crit.map(c => e.criteria[c.id] ?? ""), e.prompts, e.latency_s ?? "", e.local ? "local" : (e.cost_usd ?? ""), e.provisional ? "yes" : "",
  ]);
  return [head, rows];
}
function download(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}
function exportCsv() {
  const [h, rows] = boardRows(),
    q = v => (/[",;\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
  download("leaderboard.csv", [h, ...rows].map(r => r.map(q).join(",")).join("\n"), "text/csv");
}
function exportMd() {
  const [h, rows] = boardRows(),
    line = r => "| " + r.map(v => String(v).replace(/\|/g, "\\|")).join(" | ") + " |";
  download("leaderboard.md", [line(h), line(h.map(() => "---")), ...rows.map(line)].join("\n") + "\n", "text/markdown");
}

// ---------- Analysis ----------
function renderAnalysis() {
  renderJudges();
  renderHeat("#an-doms", lb.domains.map(d => ({ id: d, label: DEP(d) })), e => e.domains);
  $("#an-doms-sub").textContent = T(
    "One cell = the mean score of the model on the prompts of that department (all criteria mixed). Use it to pick a model for a team. The best of each column is outlined."
  );
  renderHeat(
    "#an-crits",
    [...lb.criteria.map(c => ({ id: c.id, label: critShort(c), title: c.label })), { id: "_spec", label: T("Prompt-specific") }],
    e => ({ ...e.criteria, _spec: e.specific })
  );
  $("#an-crits-sub").textContent = T(
    "One cell = the mean score the judge gave the model on that criterion, over every prompt. Use it to see where a model loses points. The best of each column is outlined."
  );
  renderHard();
  renderValue();
}

function judgeTable(es) {
  const rs = ranked(es);
  if (!rs.length) return `<div class="empty"><p>${T("This judge has graded no answer yet.")}</p></div>`;
  return (
    `<table class="data"><thead><tr><th class="num">#</th><th>${T("Model")}</th><th>${T("Score /5")}</th><th class="num">${T("Prompts")}</th></tr></thead><tbody>` +
    rs
      .map(
        e =>
          `<tr><td class="num lb-rank">${e.rank}</td><td>${modelCell(e)}</td>` +
          `<td class="lb-score"><b>${nf(e.score, 2)}</b>${e.margin != null ? `<span class="dim"> ±${nf(e.margin, 2)}</span>` : ""}${scoreBar(e.score)}</td>` +
          `<td class="num">${e.prompts}/${lb.prompts_total}</td></tr>`
      )
      .join("") +
    `</tbody></table>`
  );
}
function renderJudges() {
  $("#an-judges").innerHTML = lb.judges.length
    ? lb.judges
        .map(j => {
          const es = lb.by_judge[j.id] || [],
            miss = es.filter(e => e.score == null).length;
          return (
            `<div class="panel"><div class="panel-head"><div><h2>${esc(judgeShort(j.label))}</h2>` +
            `<p class="panel-sub">${T`${j.graded} answers graded`}${miss ? T` · ${miss} models not graded by this judge` : ""}</p></div></div>` +
            `<div class="tw">${judgeTable(es)}</div></div>`
          );
        })
        .join("")
    : `<div class="panel"><div class="empty"><p>${T("No answer graded by an AI judge yet.")}</p></div></div>`;
  sizeBars("#an-judges");
  const ag = lb.agreement,
    name = id => judgeShort((lb.judges.find(j => j.id === id) || {}).label || id);
  $("#an-agree").innerHTML = !ag.length
    ? `<div class="empty"><p>${T("Only one judge has graded answers so far.")}</p></div>`
    : ag
        .map(a =>
          !a.n
            ? `<div class="empty"><p>${T`No answer has been graded by both ${name(a.a)} and ${name(a.b)} yet. Grade the same campaign with both judges to see whether they agree.`}</p></div>`
            : `<div class="kpis">` +
              `<div class="kpi"><div class="k">${T("Answers graded by both")}</div><div class="v">${a.n}</div></div>` +
              `<div class="kpi"><div class="k">${T("Same verdict")}</div><div class="v">${nf(100 * a.same_verdict, 0)} %</div></div>` +
              `<div class="kpi"><div class="k">${T("Correlation of the scores")}</div><div class="v">${a.corr == null ? "–" : nf(a.corr, 2)}</div><div class="s">${T("1 = they rank answers the same way")}</div></div>` +
              `<div class="kpi"><div class="k">${T`Mean gap (${name(a.a)} − ${name(a.b)})`}</div><div class="v">${a.mean_diff > 0 ? "+" : ""}${nf(a.mean_diff, 2)}</div><div class="s">${T("above 0: the first judge is more lenient")}</div></div>` +
              `</div>`
        )
        .join("");
}

function renderHeat(el, cols, valuesOf) {
  const rs = ranked(lb.entries);
  if (!rs.length) {
    $(el).innerHTML = `<tbody><tr><td><div class="empty"><p>${T("No answer graded by an AI judge yet.")}</p></div></td></tr></tbody>`;
    return;
  }
  const best = Object.fromEntries(cols.map(c => [c.id, Math.max(...rs.map(e => valuesOf(e)[c.id] ?? 0))]));
  $(el).innerHTML =
    `<thead><tr><th>${T("Model")}</th>${cols.map(c => `<th class="num" title="${esc(c.title || c.label)}">${esc(c.label)}</th>`).join("")}</tr></thead><tbody>` +
    rs
      .map(e => {
        const v = valuesOf(e);
        return `<tr><td>${modelCell(e)}</td>${cols.map(c => heatCell(v[c.id], v[c.id] != null && v[c.id] === best[c.id])).join("")}</tr>`;
      })
      .join("") +
    "</tbody>";
}

function renderHard() {
  const h = lb.hardest;
  $("#an-hard-sub").textContent = T("Mean score of every model on each prompt, hardest first: the prompts where the models need help the most.");
  $("#an-hard").innerHTML = h.length
    ? `<thead><tr><th>${T("Prompt")}</th><th>${T("Department")}</th><th>${T("Mean score")}</th><th class="num">${T("Lowest")}</th><th>${T("Best model")}</th><th class="num">${T("Models")}</th></tr></thead><tbody>` +
      h
        .map(
          p =>
            `<tr><td><b>${esc(p.title)}</b><span class="dim">${esc(p.id)}</span></td><td>${esc(DEP(p.domain))}</td>` +
            `<td class="lb-score"><b>${nf(p.score, 2)}</b>${scoreBar(p.score)}</td><td class="num">${nf(p.worst, 2)}</td>` +
            `<td>${esc(mname(p.best.model))} <span class="dim">${nf(p.best.score, 2)}</span></td><td class="num">${p.models}</td></tr>`
        )
        .join("") +
      "</tbody>"
    : `<tbody><tr><td><div class="empty"><p>${T("No answer graded by an AI judge yet.")}</p></div></td></tr></tbody>`;
  sizeBars("#an-hard");
}

function renderValue() {
  const rs = ranked(lb.entries).filter(e => !e.provisional);
  const top = rs.length ? Math.max(...rs.map(e => e.score)) : null,
    near = rs.filter(e => e.score >= top - 0.5);
  const pick = (xs, f) => xs.filter(e => f(e) != null).sort((a, b) => f(a) - f(b))[0];
  const fast = pick(near, e => e.latency_s),
    cheap = pick(near, e => (e.local ? null : e.cost_usd)),
    bestE = rs[0];
  const kpi = (k, e, s) =>
    `<div class="kpi"><div class="k">${k}</div><div class="v fs16">${e ? esc(mname(e.model)) : "–"}</div><div class="s">${e ? s(e) : ""}</div></div>`;
  $("#an-value-kpis").innerHTML = rs.length
    ? kpi(T("Best score"), bestE, e => T`${nf(e.score, 2)} /5`) +
      kpi(T("Fastest of the near-best"), fast, e => T`${durTxt(e.latency_s)} per answer · ${nf(e.score, 2)} /5`) +
      kpi(T("Cheapest API of the near-best"), cheap, e => `${e.local ? T("local") : "$" + nf(e.cost_usd, 4) + T(" per answer")} · ${nf(e.score, 2)} /5`)
    : "";
  $("#an-value").innerHTML = rs.length
    ? `<thead><tr><th>${T("Model")}</th><th>${T("Score /5")}</th><th class="num">${T("Cost / answer")}</th><th class="num">${T("Cost / 100 answers")}</th><th class="num">${T("Time / answer")}</th></tr></thead><tbody>` +
      rs
        .map(
          e =>
            `<tr><td>${modelCell(e)}</td><td class="lb-score"><b>${nf(e.score, 2)}</b>${scoreBar(e.score)}</td>` +
            `<td class="num">${costTxt(e)}</td><td class="num">${e.local ? "–" : e.cost_usd == null ? "–" : "$" + nf(100 * e.cost_usd, 2)}</td>` +
            `<td class="num">${durTxt(e.latency_s)}</td></tr>`
        )
        .join("") +
      "</tbody>"
    : `<tbody><tr><td><div class="empty"><p>${T("No model graded on at least half of the prompts yet.")}</p></div></td></tr></tbody>`;
  sizeBars("#an-value");
}

// ---------- Podium: the 3 best models that are not provisional ----------
function renderPodium(rs) {
  const top = rs.filter(e => !e.provisional).slice(0, 3);
  $("#lb-podium").classList.toggle("hide", top.length < 2);
  if (top.length < 2) return;
  const bestDom = e => {
    const d = Object.entries(e.domains).sort((a, b) => b[1] - a[1])[0];
    // The department label is a config text: alone in its element, so that the translator matches it.
    return d ? `${T("Best at")} <span>${esc(DEP(d[0]))}</span> · ${nf(d[1], 2)}` : "";
  };
  const order = top.length === 3 ? [top[1], top[0], top[2]] : [top[1], top[0]];
  $("#lb-podium").innerHTML = order
    .map(
      e =>
        `<button type="button" class="pod pod-${e.rank}" data-i="${lb.entries.indexOf(e)}" title="${T("Open the details")}">` +
        `<span class="pod-rank">${e.rank}</span>${brandLogo(e.maker || mname(e.model), familyLogo(e.model))}` +
        `<b class="pod-name">${esc(mname(e.model))}</b>` +
        (e.harness !== "direct" ? `<span class="itag">${esc(e.harness)}</span>` : "") +
        `<span class="pod-score">${nf(e.score, 2)}<small> /5</small></span>` +
        `<span class="dim">${bestDom(e)}</span><span class="pod-step"></span></button>`
    )
    .join("");
  $$("#lb-podium [data-i]").forEach(b => (b.onclick = () => openDetails(lb.entries[+b.dataset.i])));
}

// ---------- Details of one model (drawer): criteria, departments, every prompt, team feedback ----------
let detailOpen = false;
async function openDetails(e) {
  if (!detailOpen) drawerFocus("#lb-d-close");
  detailOpen = true;
  $("#lb-drawer").classList.remove("hide");
  $("#lb-d-title").textContent = mname(e.model) + (e.harness !== "direct" ? " + " + e.harness : "");
  const v = e.verdicts,
    prompts = state.cat?.prompts || [];
  let fb = [];
  try {
    fb = (await api("/api/reviews")).reviews.filter(
      x => x.criterion === FEEDBACK && x.comment && x.model === e.model && x.harness === e.harness
    );
  } catch {}
  const fbN = pid => fb.filter(x => x.prompt_id === pid).length;
  const rows = prompts
    .map(p => ({ p, s: e.by_prompt[p.id] }))
    .sort((a, b) => (a.s == null) - (b.s == null) || (a.s ?? 0) - (b.s ?? 0));
  const kpi = (k, val, sub) => `<div class="kpi"><div class="k">${k}</div><div class="v">${val}</div><div class="s">${sub || ""}</div></div>`;
  $("#lb-d-body").innerHTML =
    `<p class="panel-sub">${esc(e.local ? e.machines.join(", ") : T("Cloud API"))} · ${T`graded by ${e.judges.map(judgeShort).join(", ") || "–"}`}</p>` +
    `<div class="kpis mt-16">` +
    kpi(T("Rank"), e.rank ?? "–", e.provisional ? T("provisional") : "") +
    kpi(T("Score /5"), e.score == null ? "–" : nf(e.score, 2), e.margin != null ? `± ${nf(e.margin, 2)}` : "") +
    kpi(T("Verdicts"), `${v.pass} · ${v.partial} · ${v.fail}`, T("pass · partial · fail")) +
    kpi(T("Prompts graded"), `${e.prompts}/${lb.prompts_total}`, T`${e.graded} answers`) +
    `</div>` +
    `<h3 class="jc-h">${T("By criterion")}</h3><table class="data heat"><thead><tr>` +
    lb.criteria.map(c => `<th class="num" title="${esc(c.label)}">${esc(critShort(c))}</th>`).join("") +
    `<th class="num">${T("Prompt-specific")}</th></tr></thead><tbody><tr>` +
    lb.criteria.map(c => heatCell(e.criteria[c.id])).join("") +
    heatCell(e.specific) +
    `</tr></tbody></table>` +
    `<h3 class="jc-h">${T("By department")}</h3><div class="tw"><table class="data heat"><thead><tr>` +
    lb.domains.map(d => `<th class="num">${esc(DEP(d))}</th>`).join("") +
    `</tr></thead><tbody><tr>${lb.domains.map(d => heatCell(e.domains[d])).join("")}</tr></tbody></table></div>` +
    `<h3 class="jc-h">${T("Every prompt, weakest first")}</h3><div class="tw"><table class="data"><thead><tr>` +
    `<th>${T("Prompt")}</th><th>${T("Department")}</th><th>${T("Score /5")}</th><th class="num">${T("Team feedback")}</th><th></th></tr></thead><tbody>` +
    rows
      .map(
        ({ p, s }) =>
          `<tr><td><b>${esc(p.title || p.id)}</b></td><td>${esc(DEP(p.domain))}</td>` +
          (s == null
            ? `<td class="mut">${T("not graded")}</td>`
            : `<td class="lb-score"><b>${nf(s, 2)}</b>${scoreBar(s)}</td>`) +
          `<td class="num">${fbN(p.id) || "–"}</td>` +
          `<td class="num"><button type="button" class="link-btn" data-ans="${esc(p.id)}">${T("Answers →")}</button></td></tr>`
      )
      .join("") +
    `</tbody></table></div>`;
  sizeBars("#lb-d-body");
  $$("#lb-d-body [data-ans]").forEach(
    b =>
      (b.onclick = () => {
        closeDetails();
        openAnswers(b.dataset.ans, e.model, e.harness);
      })
  );
}
function closeDetails() {
  if (!detailOpen) return;
  detailOpen = false;
  $("#lb-drawer").classList.add("hide");
  drawerRestore();
}

// Runs once, from main.js, when every module is loaded: event bindings of this file.
export function initLeaderboard() {
  $("#lb-common").onchange = loadBoard;
  $("#lb-csv").onclick = exportCsv;
  $("#lb-md").onclick = exportMd;
  $("#lb-d-close").onclick = closeDetails;
  $("#lb-bd").onclick = closeDetails;
  document.addEventListener("keydown", ev => {
    if (ev.key === "Escape" && detailOpen && !document.querySelector("dialog[open]")) closeDetails();
  });
}
