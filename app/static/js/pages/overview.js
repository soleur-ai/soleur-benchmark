// Overview tab (home page): 4 key figures, the campaign running on this PC, the leaderboard, recent team activity.
// Data: /api/team (campaigns shared by every PC), /api/summary (pass rate per configuration), /api/campaigns (this PC).
// Shared files come from other PCs: every value is escaped (esc) before being put in the page.
import { state } from "../state.js";
import { $, ask, api, esc, mname } from "../core.js";
import { toast } from "../ui/toast.js";
import { show } from "../ui/router.js";
import { catName as ovCat, profileTags } from "../ui/tags.js";

let ovTimer = null,
  strengths = null, // /api/strengths: gap of each model x harness per domain and per skill
  boardSum = null, // /api/summary of the leaderboard
  focus = ""; // "" = overall score, "d:<domain>" or "s:<skill id>" = ranking on that category


const ovPct = x => (x == null ? "–" : Math.round(100 * x) + "%");
const ovModel = id => {
  const m = ((state.cat && state.cat.models) || []).find(x => x.id === id);
  return m ? m.label.replace(/\s*\(.*\)\s*$/, "") : mname(id);
};
const ovHarness = h =>
  h === "direct"
    ? T("no harness")
    : (((state.cat && state.cat.harnesses) || []).find(x => x.id === h) || { label: h }).label;
const ovMachine = m =>
  String(m || "")
    .replace(/\s*Laptop GPU/i, "")
    .replace(/^(sans|no) GPU\s*·\s*/i, "CPU ");
function ovAgo(iso) {
  if (!iso) return "–";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return T("just now");
  if (s < 3600) return T`${Math.floor(s / 60)} min ago`;
  if (s < 86400) return T`${Math.floor(s / 3600)} h ago`;
  if (s < 86400 * 7) return T`${Math.floor(s / 86400)} d ago`;
  return new Date(iso).toLocaleDateString(I18N.lang === "fr" ? "fr-FR" : "en-GB", { day: "numeric", month: "short" });
}

// Number that counts up to its value (skipped if the system asks for less motion).
function ovCount(el, to, suffix) {
  const reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduce || !to) {
    el.textContent = to.toLocaleString("en-US") + (suffix || "");
    return;
  }
  const t0 = performance.now(),
    d = 600;
  const step = now => {
    const k = Math.min(1, (now - t0) / d),
      e = 1 - Math.pow(1 - k, 3);
    el.textContent = Math.round(to * e).toLocaleString("en-US") + (suffix || "");
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function ovStat({ label, value, suffix, text, sub, icon }) {
  return (
    `<div class="stat"><div class="stat-k">${icon}${esc(label)}` +
    `</div>
    <div class="stat-v"${value != null ? ` data-count="${value}" data-suffix="${esc(suffix || "")}"` : ""}>` +
    `${value != null ? "0" : esc(text)}</div>
    <div class="stat-s">${sub}</div></div>`
  );
}
const OV_ICON = p =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">` +
  `${p}</svg>`;

export async function loadOverview() {
  clearTimeout(ovTimer);
  const stats = $("#ov-stats");
  if (!stats.children.length) stats.innerHTML = '<div class="stat skeleton"></div>'.repeat(4);
  const [team, sum, local, arch, str] = await Promise.all([
    api("/api/team").catch(() => null),
    // Leaderboard: every PC's results (pc=*), not only this PC's
    api("/api/summary?pc=*").catch(() => null),
    api("/api/campaigns").catch(() => []),
    api("/api/archive").catch(() => null),
    // Strengths and weaknesses of each model, from the AI judge grades of every PC (app/strengths.py)
    api("/api/strengths").catch(() => null),
  ]);
  strengths = str;
  renderOverviewStats(team, sum, arch);
  renderOverviewLive(local);
  boardSum = sum;
  renderOverviewBoard();
  renderOverviewActivity(team);
  ovTimer = setTimeout(refreshOverviewLive, 5000);
}
// While the page is open, only the "running now" card refreshes (every 5 s): the rest is reloaded when the page opens.
async function refreshOverviewLive() {
  if (state.curTab !== "overview") return;
  renderOverviewLive(await api("/api/campaigns").catch(() => []));
  ovTimer = setTimeout(refreshOverviewLive, 5000);
}

// When a campaign ended (shared file), else when it was launched: a long campaign launched first can end last.
const ovWhen = c => String(c.finished_at || c.created_at || "");
// Same rule as History: archived by hand by the team (latest choice wins), else automatically when made with an
// older version of the prompts. Archived campaigns are left out of the figures.
function isArchived(c, arch) {
  const e = arch && arch.entries && arch.entries[c.file];
  if (e) return !!e.archived;
  const cur = (arch && arch.prompts_version) || state.cat.prompts_version;
  return !!c.prompts_version && !!cur && c.prompts_version !== cur;
}

function renderOverviewStats(team, sum, arch) {
  const camps = ((team && team.campaigns) || []).filter(c => !isArchived(c, arch));
  const runs = camps.reduce((a, c) => a + (c.success || 0), 0);
  const checked = camps.reduce((a, c) => a + (c.checked || 0), 0),
    passed = camps.reduce((a, c) => a + (c.passed || 0), 0);
  const pcs = new Set(camps.map(c => c.pc)).size;
  const rows = ((sum && sum.rows) || []).filter(r => r.checked >= 3);
  const best = rows.slice().sort((a, b) => b.pass_rate - a.pass_rate || b.runs - a.runs)[0];
  const last = camps.slice().sort((a, b) => ovWhen(b).localeCompare(ovWhen(a)))[0];
  const html = [
    ovStat({
      label: T("Runs"),
      value: runs,
      icon: OV_ICON('<path d="M3 12h4l3-8 4 16 3-8h4"/>'),
      sub: T`${camps.length} campaign${camps.length > 1 ? "s" : ""} · ${pcs} PC${pcs > 1 ? "s" : ""}`,
    }),
    best
      ? ovStat({
          label: T("Best model"),
          text: ovModel(best.model),
          icon: OV_ICON(
            '<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0z"/>' +
              '<path d="M17 5h3v2a3 3 0 0 1-3 3M7 5H4v2a3 3 0 0 0 3 3"/>'
          ),
          sub:
            `<b class="up">${ovPct(best.pass_rate)}` +
            T`</b> checks passed · ${esc(ovHarness(best.harness))} · ${esc(ovMachine(best.machine))}`,
        })
      : ovStat({
          label: T("Best model"),
          text: "–",
          icon: OV_ICON('<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0z"/>'),
          sub: T("No checked run yet"),
        }),
    ovStat({
      label: T("Pass rate"),
      value: checked ? Math.round((100 * passed) / checked) : 0,
      suffix: "%",
      icon: OV_ICON('<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/>'),
      sub: T`${passed.toLocaleString("en-US")} of ${checked.toLocaleString("en-US")} checked runs`,
    }),
    last
      ? ovStat({
          label: T("Last campaign"),
          text: last.name || T("Untitled"),
          icon: OV_ICON('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),
          sub: `${esc(last.author || last.pc)} · ${esc(ovMachine(last.machine))} · ${esc(ovAgo(ovWhen(last)))}`,
        })
      : ovStat({
          label: T("Last campaign"),
          text: "–",
          icon: OV_ICON('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),
          sub: T("Nothing shared yet"),
        }),
  ].join("");
  const el = $("#ov-stats"),
    first = el.querySelector(".skeleton");
  el.innerHTML = html;
  el.querySelectorAll("[data-count]").forEach(v =>
    first
      ? ovCount(v, +v.dataset.count, v.dataset.suffix)
      : (v.textContent = (+v.dataset.count).toLocaleString("en-US") + v.dataset.suffix)
  );
}

function renderOverviewLive(local) {
  const el = $("#ov-live"),
    run = (local || []).find(c => c.status === "running");
  if (!run) {
    el.innerHTML =
      `<div class="panel-head"><div><h2>${T("On this PC")}</h2>` +
      `<p class="panel-sub">${T("No campaign running.")}</p></div></div>
      <div class="empty">` +
      `${OV_ICON('<path d="M5 3l14 9-14 9z"/>')}` +
      `<p>${T("Pick models, harnesses and prompts, then launch: progress shows up here live.")}</p>
      <button class="sec" type="button" data-go="new">${T("Set up a campaign")}</button>` +
      `</div>`;
    return;
  }
  // With an AI judge, the campaign ends when the judge has graded the answers: count its grades as steps too.
  const done = (run.counts.success || 0) + (run.counts.error || 0),
    j = run.judge && run.judge.total ? run.judge : null,
    steps = run.total + (j ? j.total : 0),
    pct = steps ? Math.round((100 * (done + (j ? j.done : 0))) / steps) : 0;
  el.innerHTML =
    `<div class="panel-head"><div><h2><i class="dot live"></i> ${T("Running now")}</h2>` +
    `<p class="panel-sub">${T`Campaign #${esc(run.id)}`}${run.name ? " · " + esc(run.name) : ""}</p>` +
    `</div>
      <button class="sec" type="button" data-go="campaigns">${T("Open")}</button>` +
    `</div>
    <div class="live-num"><b>${done}</b><span>${T`/ ${esc(run.total)} runs`}</span><em>` +
    `${pct}%</em>` +
    `</div>
    <div class="progress running" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100">` +
    `<i style="width:${pct}%"></i></div>
    <p class="panel-sub">` +
    `${run.counts.error ? `<span class="s-error">${T`${esc(run.counts.error)} error${run.counts.error > 1 ? "s" : ""}`}</span> · ` : ""}${T`${esc(run.counts.success || 0)} done`}` +
    (j
      ? ` · ${j.phase === "grading" ? T`AI judge grading: ${esc(j.done)}/${esc(j.total)}` : T`then AI judge: ${esc(j.total)} answer(s) to grade`}`
      : "") +
    `</p>`;
}

// Filter of the leaderboard: overall score, or one domain / one skill (which model for which task).
function renderOverviewFocus() {
  const box = $("#ov-focus-box");
  if (!strengths || !strengths.domains) {
    box.innerHTML = "";
    return;
  }
  const opt = (v, t) => `<option value="${esc(v)}"${v === focus ? " selected" : ""}>${esc(t)}</option>`;
  box.innerHTML =
    `<label class="mut">${T("Best for")} <select id="ov-focus">` +
    opt("", T("Overall score")) +
    `<optgroup label="${T("Domain")}">${strengths.domains.map(d => opt("d:" + d, ovCat("domain", d))).join("")}</optgroup>` +
    `<optgroup label="${T("Skill")}">${strengths.skills.map(k => opt("s:" + k.id, ovCat("skill", k.id))).join("")}</optgroup>` +
    `</select></label>` +
    `<button type="button" class="sec" id="ov-sum-btn" title="${T("The AI judge writes a one-line profile of each model from the computed statistics")}">${T("Profile with the AI judge")}</button>`;
  $("#ov-sum-btn").onclick = writeProfiles;
  $("#ov-focus").onchange = e => {
    focus = e.target.value;
    renderOverviewBoard();
  };
}

// Gap (points out of 5, vs the other models on the same tasks) of a leaderboard row for the chosen category.
function ovGap(r) {
  const [axis, id] = [focus[0] === "d" ? "domains" : "skills", focus.slice(2)],
    g = strengths && strengths.configs[`${r.model}|${r.harness}`];
  const x = g && g[axis][id];
  return x && x.n >= strengths.min_runs ? x : null;
}

const ovTags = r => profileTags(strengths && strengths.configs[`${r.model}|${r.harness}`], strengths && strengths.domains.length);
// One-line profile written by the AI judge, under the row (untrusted text: escaped).
function ovSum(r) {
  const g = strengths && strengths.configs[`${r.model}|${r.harness}`];
  return g && g.summary ? `<span class="lb-sum" title="${esc(g.summary.judge_label)}">${esc(g.summary.text)}</span>` : "";
}

// Button: the AI judge writes a one-line profile of every model that has none (or an out-of-date one): one paid call each.
async function writeProfiles() {
  const todo = Object.entries(strengths.configs).filter(([, c]) => !c.summary && c.answers > 0);
  if (!todo.length) return toast(T("Every profile is up to date"));
  if (!(await ask(T("Write the profiles with the AI judge?"), T`${todo.length} model(s), one short call each (paid API, a few cents at most).`, T("Write")))) return;
  const btn = $("#ov-sum-btn");
  let done = 0,
    failed = null;
  for (const [k] of todo) {
    btn.disabled = true;
    btn.textContent = T`Writing… ${done}/${todo.length}`;
    const [model, harness] = k.split("|");
    try {
      await api("/api/strengths/summary", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model, harness }),
      });
    } catch (e) {
      failed = failed || e.message;
    }
    done++;
  }
  strengths = await api("/api/strengths").catch(() => strengths);
  renderOverviewBoard();
  toast(failed ? T("Some profiles failed: ") + failed : T("Profiles written"), failed ? "ko" : undefined);
}

function renderOverviewBoard() {
  const sum = boardSum;
  renderOverviewFocus();
  // Rows: one per model x harness, with the score adjusted for task difficulty and coverage (app/strengths.py:
  // every PC pooled). Without it (server error), the plain summary rows.
  let rows = strengths && strengths.configs
    ? Object.entries(strengths.configs).map(([k, c]) => {
        const [model, harness] = k.split("|");
        return { model, harness, judge: { score: c.score, graded: c.answers } };
      })
    : ((sum && sum.rows) || []).filter(r => r.judge && r.judge.score != null);
  if (focus) {
    // Ranked on the gap of the chosen category; models without enough graded answers there come last.
    rows = rows
      .map(r => ({ r, g: ovGap(r) }))
      .sort((a, b) => (b.g ? b.g.gap : -99) - (a.g ? a.g.gap : -99))
      .slice(0, 10);
  } else {
    // Ranked on the AI judge: mean of its scores out of 5 (every criterion of every graded answer)
    rows = rows
      .sort((a, b) => b.judge.score - a.judge.score || b.judge.graded - a.judge.graded)
      .slice(0, 6)
      .map(r => ({ r, g: null }));
  }
  const g = sum && (sum.groups || []).find(x => x.id === sum.group),
    pc = sum && (sum.pcs || []).find(p => p.pc === sum.pc);
  $("#ov-board-sub").textContent = rows.length
    ? (focus
        ? T`Gap vs the other models on the same tasks (points out of 5): ${ovCat(focus[0] === "d" ? "domain" : "skill", focus.slice(2))}`
        : strengths && strengths.configs
          ? T("AI judge score out of 5, adjusted for task difficulty and for the departments not evaluated")
          : T("Mean AI judge score, out of 5")) +
      (sum.pc === "*" ? " · " + T("every PC of the team") : pc ? " · " + ovMachine(pc.machine) : "") +
      (g && g.num_ctx ? " · " + T`context ${g.num_ctx.toLocaleString("en-US")}` : "")
    : "";
  if (!rows.length) {
    $("#ov-board").innerHTML = `<div class="empty"><p>${T("No answer graded by the AI judge yet.")}</p></div>`;
    return;
  }
  $("#ov-board").innerHTML = rows
    .map(({ r, g }, i) => {
      const pct = focus ? (g ? Math.max(2, Math.min(100, Math.round(50 + 25 * g.gap))) : 0) : Math.round((100 * r.judge.score) / 5),
        val = focus
          ? g
            ? `<span title="${T`${g.n} answers`}">${(g.gap > 0 ? "+" : "") + g.gap.toFixed(1)}</span>`
            : `<span title="${T("Not evaluated here: too few graded answers")}">–</span>`
          : `${r.judge.score.toFixed(1)}<small>/5</small>`;
      return (
        `<div class="lb${i === 0 && (!focus || g) ? " top" : ""}">
      <span class="lb-rank">${i + 1}` +
        `</span>
      <span class="lb-name"><b>${esc(ovModel(r.model))}</b><small>` +
        `${esc(ovHarness(r.harness))} · ${T`${esc(r.judge.graded)} graded`}</small>${ovTags(r)}` +
        `</span>
      <span class="lb-track"><i style="width:${pct}%">` +
        `</i></span>
      <span class="lb-v" title="${T`${esc(r.judge.graded)} answer(s) graded`}">${val}</span>${ovSum(r)}</div>`
      );
    })
    .join("");
}

function renderOverviewActivity(team) {
  const camps = ((team && team.campaigns) || [])
    .slice()
    .sort((a, b) => ovWhen(b).localeCompare(ovWhen(a)))
    .slice(0, 6);
  if (!camps.length) {
    $("#ov-activity").innerHTML =
      `<div class="empty"><p>${T("No campaign shared yet. Finished campaigns are shared automatically.")}</p></div>`;
    return;
  }
  $("#ov-activity").innerHTML =
    `<table class="data anim"><thead><tr><th>${T("Campaign")}</th><th>${T("By")}</th><th>${T("Machine")}</th>` +
    `<th>${T("Models")}</th><th class="n">${T("Runs")}</th><th class="n">${T("Passed")}</th><th class="n">${T("When")}</th>` +
    `</tr></thead><tbody>` +
    `${camps
      .map(c => {
        const ms = (c.config && c.config.models) || [];
        return `<tr><td><b>${esc(c.name || T("Untitled"))}</b></td><td>${esc(c.author || c.pc)}</td><td class="mut">${esc(ovMachine(c.machine) || "–")}</td>
        <td class="mut">${esc(ms.slice(0, 2).map(ovModel).join(", "))}${ms.length > 2 ? ` +${ms.length - 2}` : ""}</td>
        <td class="n">${esc(c.success || 0)}</td><td class="n">${c.checked ? `<span class="badge ${c.passed / c.checked >= 0.5 ? "ok" : "warn"}">${esc(c.passed)}/${esc(c.checked)}</span>` : "–"}</td>
        <td class="n mut">${esc(ovAgo(ovWhen(c)))}</td></tr>`;
      })
      .join("")}` +
    `</tbody></table>`;
}

// Runs once, from main.js, when every module is loaded: event bindings of this file.
export function initOverview() {
  // Buttons with data-go="tab" open that tab (Overview, empty states…).
  document.addEventListener("click", e => {
    const b = e.target.closest("[data-go]");
    if (b) show(b.dataset.go);
  });
  $("#ov-new").onclick = () => show("new");
}
