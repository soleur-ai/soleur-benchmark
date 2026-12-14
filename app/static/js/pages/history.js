// History and sharing tab: one list of campaigns (this PC + the team's shared ones, branch resultats) with filters;
// a click opens the answers in the drawer on the right.
import { state } from "../state.js";
import {
  $,
  $$,
  JSON_POST,
  api,
  ask,
  cname,
  drawerFocus,
  drawerRestore,
  esc,
  f,
  mname,
  note,
  pill,
  segInit,
  segValue,
  staleBadge,
} from "../core.js";
import { JUDGE_VERDICT, judgmentView, loadCampaigns } from "./campaigns.js";
import { staleTag } from "./compare.js";
import { answer, filesView } from "../render.js";
import { toast } from "../ui/toast.js";

let selCamp = null,
  selKey = null,
  lastCamps = [],
  lastTeam = null,
  lastArchive = null,
  histRows = [];
export async function loadResults() {
  try {
    lastCamps = await api("/api/campaigns");
  } catch (e) {
    $("#rmsg").textContent = e.message;
  }
  await loadTeam();
}

// ---------- Rows: this PC + team, a campaign of this PC already shared is listed once ----------
const fileName = p =>
  String(p || "")
    .split(/[\\/]/)
    .pop();
const dateOf = s =>
  String(s || "")
    .slice(0, 16)
    .replace("T", " ");
function buildRows() {
  const t = lastTeam || { campaigns: [], pc: "" },
    mine = new Set(lastCamps.map(c => fileName(c.share_file)).filter(Boolean));
  const pc = lastCamps.map(c => ({
    src: "pc",
    key: "pc:" + c.id,
    id: c.id,
    name: c.name,
    date: dateOf(c.created_at),
    author: T("This PC"),
    pcName: t.pc,
    machine: c.machine || "",
    models: c.config?.models || [],
    harnesses: c.config?.harnesses || [],
    success: c.counts.success || 0,
    total: c.total,
    errors: c.counts.error || 0,
    passed: c.passed,
    checked: c.checked,
    stale: c.stale_runs,
    camp: c,
    old: c.prompts_current === false,
    archKey: c.share_file ? fileName(c.share_file) : `pc:${t.pc}:${c.id}`,
  }));
  const team = t.campaigns
    .filter(c => !mine.has(c.file))
    .map(c => ({
      src: "team",
      key: "team:" + c.file,
      file: c.file,
      name: c.name,
      date: dateOf(c.finished_at || c.created_at),
      author: c.author || c.pc,
      pcName: c.pc,
      machine: c.machine || "",
      models: c.config?.models || [],
      harnesses: c.config?.harnesses || [],
      success: c.success,
      total: null,
      errors: 0,
      passed: c.passed,
      checked: c.checked,
      stale: c.stale_runs,
      old: c.prompts_current === false,
      archKey: c.file,
    }));
  // Archived = manual choice of the team (most recent wins), else automatic when one of its prompts changed since
  // (r.old, computed by the server prompt by prompt: adding prompts to the benchmark archives nothing)
  const arch = lastArchive || { entries: {} };
  for (const r of [...pc, ...team]) {
    const e = arch.entries[r.archKey];
    r.archived = e ? e.archived : r.old;
    r.arch = e || null;
  }
  histRows = [...pc, ...team].sort((a, b) => b.date.localeCompare(a.date));
}

// ---------- Filters ----------
const FILTERS = [
  ["h-who", r => [r.author], T("Everyone")],
  ["h-machine", r => [r.machine || "–"], T("All machines")],
  ["h-model", r => r.models.map(mname), T("All models")],
  ["h-harness", r => r.harnesses, T("All harnesses")],
];
function fillFilters() {
  for (const [id, get, all] of FILTERS) {
    const s = $("#" + id),
      cur = s.value,
      vals = [...new Set(histRows.flatMap(get))].filter(Boolean).sort((a, b) => a.localeCompare(b));
    s.innerHTML =
      `<option value="">${all}</option>` + vals.map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
    s.value = vals.includes(cur) ? cur : "";
    s.toggleAttribute("data-all", !s.value);
  }
}
function filteredRows() {
  const src = segValue("h-source"),
    q = $("#h-search").value.trim().toLowerCase();
  const sel = Object.fromEntries(FILTERS.map(([id]) => [id, $("#" + id).value]));
  const any = src || q || Object.values(sel).some(Boolean);
  $("#h-reset").classList.toggle("hide", !any);
  const arch = segValue("h-arch") || "active";
  return histRows.filter(
    r =>
      (arch === "all" || (arch === "archived") === r.archived) &&
      (!src || r.src === src) &&
      FILTERS.every(([id, get]) => !sel[id] || get(r).includes(sel[id])) &&
      (!q ||
        `${r.name} ${r.author} ${r.machine} ${r.models.join(" ")} ${r.harnesses.join(" ")}`.toLowerCase().includes(q))
  );
}

// ---------- Table ----------
function chips(list, max = 2) {
  const a = list
    .slice(0, max)
    .map(x => `<span class="chip-m" title="${esc(x)}">${esc(x)}</span>`)
    .join("");
  return (
    a +
    (list.length > max
      ? `<span class="chip-m more" title="${esc(list.slice(max).join(", "))}">+${list.length - max}</span>`
      : "")
  );
}
function shareCell(c) {
  if (c.status === "running") return `<span class="dim">${T("at the end")}</span>`;
  const st = c.share_status,
    btn = l => ` <button type="button" class="sec btn-s" data-share="${c.id}">${l}</button>`;
  if (st === "ok") return `<span class="pill s-success" title="${esc(c.share_file)}">${T("Shared")}</span>`;
  if (st === "en cours") return `<span class="pill s-running">${T("Sending…")}</span>`;
  if (!(c.counts.success > 0))
    return `<span class="dim" title="${T("Nothing to share")}">${T("No successful run")}</span>`;
  if (st === "erreur")
    return `<span class="pill s-error" title="${esc(c.share_error)}">${T("Error")}</span>` + btn(T("Retry"));
  return `<span class="dim" title="${esc(c.share_error || "")}">${T("Not shared")}</span>` + btn(T("Share"));
}
function archTags(r) {
  return (
    (r.old
      ? `<span class="itag" title="${T("Made with an older version of the benchmark prompts")}">${T("Old prompts")}</span>`
      : "") + (r.archived ? `<span class="itag">${T("Archived")}</span>` : "")
  );
}
function renderHistory() {
  const rows = filteredRows(),
    n = histRows.length,
    na = histRows.filter(r => r.archived).length;
  $("#h-arch [data-o=active]").textContent = T`Active ${n - na}`;
  $("#h-arch [data-o=archived]").textContent = T`Archived ${na}`;
  const head =
    `<thead><tr><th>${T("Campaign")}</th><th>${T("Who · machine")}</th><th>${T("Models")}</th><th>${T("Harnesses")}</th>` +
    `<th class="n" title="${T("Successful runs")}">${T("Runs OK")}</th>` +
    `<th class="n" title="${T("Answers that passed the automatic checks")}">${T("Checks")}</th><th>${T("Sharing")}</th>` +
    `</tr></thead>`;
  $("#htable").innerHTML =
    head +
    "<tbody>" +
    (rows
      .map(r => {
        const who = r.src === "pc" ? `<span class="me">${T("This PC")}</span>` : esc(r.author);
        return (
          `<tr data-key="${esc(r.key)}" class="click${r.key === selKey ? " sel" : ""}" tabindex="0">` +
          `<td><span class="cname"><b>${esc(r.name)}${staleBadge(r.stale)}</b><small>` +
          `${esc(r.date)}${r.src === "pc" ? ` · #${r.id}` : ""}</small>` +
          `${r.old || r.archived ? `<span class="arch-tags">${archTags(r)}</span>` : ""}</span></td>` +
          `<td><span class="who">${who}<small title="${esc(r.machine || r.pcName || "")}">` +
          `${esc(r.machine || r.pcName || "–")}</small></span></td>` +
          `<td><span class="chips">${chips(r.models.map(mname))}</span></td><td><span class="chips">` +
          `${chips(r.harnesses, 3)}</span></td>` +
          `<td class="num">${r.success}${r.total != null ? `<small> / ${r.total}</small>` : ""}</td>` +
          `<td class="num">${r.checked ? `${r.passed}<small> / ${r.checked}</small>` : "–"}</td>` +
          `<td class="share">` +
          `${r.src === "pc" ? shareCell(r.camp) : `<span class="dim" title="${T("Shared by a teammate")}">${T("Team")}</span>`}` +
          `</td></tr>`
        );
      })
      .join("") ||
      `<tr><td colspan="7"><div class="empty"><p>${
        !n
          ? T("No campaign yet: launch one, or fetch the team's results.")
          : segValue("h-arch") === "active" && na === n
            ? T("Every campaign is archived. Click Archived to see them.")
            : T("No campaign matches these filters.")
      }</p></div></td></tr>`) +
    "</tbody>";
  $$("#htable tr[data-key]").forEach(tr => (tr.onclick = () => openHistory(tr.dataset.key))); // Enter / Space: core.js (tr.click)
  $$("#htable [data-share]").forEach(
    b =>
      (b.onclick = e => {
        e.stopPropagation();
        shareCampaign(b);
      })
  );
}
async function shareCampaign(b) {
  b.disabled = true;
  b.textContent = T("Sending…");
  $("#rmsg").textContent = "";
  try {
    await api(`/api/campaigns/${b.dataset.share}/share`, { method: "POST" });
    toast(T("Campaign shared with the team"));
  } catch (err) {
    $("#rmsg").textContent = T("Sharing failed: ") + err.message;
  }
  loadResults();
}

// ---------- Team state: GitHub box, last update, auto-sync ----------
let teamPoll = null,
  autoSynced = false;
// Help box when this PC cannot send / fetch (not connected to GitHub, no rights, network).
function ghBox(t) {
  const g = t.github;
  if (!g || g.kind === "disabled" || g.ok) return "";
  const title =
    {
      auth: T("This PC is not connected to GitHub"),
      rights: T("No permission to write to the repository"),
      network: T("GitHub cannot be reached"),
    }[g.kind] || T("Results cannot be sent");
  return (
    `<div class="notice"><div class="notice-row"><b class="warn">⚠ ${esc(title)}</b>` +
    `<button type="button" class="sec" id="gh-recheck">${T("Check again")}</button></div>` +
    `<ol>` +
    `${g.help.map(h => `<li>${esc(h).replace(/(\.\/scripts\/github\.sh|scripts\\github\.bat)/, "<code>$1</code>")}</li>`).join("")}` +
    `</ol>` +
    `<p title="${esc(g.message)}">${T("Your campaigns stay on this PC and will be sent as soon as it works.")}</p></div>`
  );
}
async function loadTeam() {
  let t;
  try {
    t = await api("/api/team");
  } catch (e) {
    $("#tmsg").textContent = e.message;
    t = null;
  }
  if (t) {
    lastTeam = t;
    $("#tmsg").textContent = "";
  }
  t = lastTeam || { campaigns: [], github: null, pc: "" };
  $("#team-gh").innerHTML = ghBox(t);
  const sa = $("#share-all");
  if (!sa.disabled) {
    sa.classList.toggle("hide", !t.unshared || !!t.available);
    sa.textContent = T`Share ${t.unshared} campaign${t.unshared > 1 ? "s" : ""}`;
    sa.title = T("Send the finished campaigns not shared yet to the team");
  }
  const bv = $("#gh-recheck");
  if (bv) bv.onclick = () => $("#team-sync").onclick();
  const sy = t.sync,
    when = x =>
      x
        ? new Date(x).toLocaleString(I18N.lang === "fr" ? "fr-FR" : "en-GB", { dateStyle: "short", timeStyle: "short" })
        : "";
  const g = t.github,
    acct = g && g.ok && g.account ? ` · GitHub: ${esc(g.account)}` : "";
  $("#team-meta").innerHTML =
    (t.available
      ? `<span class="warn">${T`Sharing unavailable: ${esc(I18N.TS(t.available))}.`}</span>`
      : t.syncing
        ? T("Updating…")
        : sy
          ? sy.ok
            ? T`Team results updated ${when(sy.at)} · ${sy.files} shared`
            : `<span class="warn">${T`Update failed (${when(sy.at)})`}</span>`
          : T("Team results not fetched yet")) +
    `${acct} <span title="${T("Name of this PC in the shared files (set PC_NAME to change it)")}">${T`· this PC: ${esc(t.pc)}`}` +
    `</span>`;
  clearTimeout(teamPoll);
  if (t.syncing)
    teamPoll = setTimeout(() => {
      if (state.curTab === "results") loadResults();
    }, 2000);
  else if (lastTeam && !t.available && !autoSynced && (!sy || Date.now() - new Date(sy.at) > 5 * 60e3)) {
    autoSynced = true;
    $("#team-sync").onclick();
  }
  try {
    lastArchive = await api("/api/archive");
  } catch {}
  buildRows();
  fillFilters();
  renderHistory();
}

// ---------- Drawer: answers of one campaign ----------
function closeHistory() {
  const open = !$("#hdrawer").classList.contains("hide");
  selKey = null;
  selCamp = null;
  $("#hdrawer").classList.add("hide");
  $$("#htable tr.sel").forEach(tr => tr.classList.remove("sel"));
  if (open) drawerRestore();
}

async function openHistory(key) {
  const r = histRows.find(x => x.key === key);
  if (!r) return;
  selKey = key;
  selCamp = r.src === "pc" ? r.id : null;
  $$("#htable tr[data-key]").forEach(tr => tr.classList.toggle("sel", tr.dataset.key === key));
  if ($("#hdrawer").classList.contains("hide")) drawerFocus("#hclose");
  $("#hdrawer").classList.remove("hide");
  $("#resp-title").textContent = r.name;
  fillDrawerHead(r);
  $("#resp-list").innerHTML = '<div class="skeleton"></div>';
  let rs;
  try {
    if (r.src === "pc") rs = await api(`/api/campaigns/${r.id}/responses`);
    else
      rs = [...(await api("/api/team/" + encodeURIComponent(r.file))).runs].sort(
        (a, b) =>
          (a.prompt_id + a.model + a.harness).localeCompare(b.prompt_id + b.model + b.harness) ||
          a.repetition - b.repetition
      );
  } catch (e) {
    $("#resp-list").innerHTML = `<p class="msg">${esc(e.message)}</p>`;
    return;
  }
  if (selKey === key) renderResponses(rs);
}
// Drawer header: who / when, archive state, Archive / Unarchive (+ Delete for a campaign of this PC)
function fillDrawerHead(r) {
  const why = r.arch
    ? r.archived
      ? T`Archived by ${esc(r.arch.by)} on ${esc(r.arch.at.slice(0, 10))}`
      : T`Unarchived by ${esc(r.arch.by)} on ${esc(r.arch.at.slice(0, 10))}`
    : r.old
      ? T("Archived automatically: made with an older version of the benchmark prompts")
      : "";
  $("#resp-meta").innerHTML =
    `${r.src === "pc" ? T("This PC") : esc(r.author)} · ${esc(r.machine || r.pcName || "–")} · ${esc(r.date)}` +
    (why ? `<br>${why}` : "");
  $("#resp-acts").innerHTML =
    `<button type="button" class="sec btn-s" id="h-archbtn">${r.archived ? T("Unarchive") : T("Archive")}</button>` +
    (r.src === "pc" && r.camp.status !== "running"
      ? ` <button type="button" class="sec btn-s btn-del" data-delc="${r.id}" data-name="${esc(r.name)}">${T("Delete")}</button>`
      : "");
  $("#h-archbtn").onclick = () => setArchived(r, !r.archived);
  bindDeleteCampaign("#resp-acts");
}
async function setArchived(r, archived) {
  const b = $("#h-archbtn");
  b.disabled = true;
  try {
    lastArchive = await api("/api/archive", JSON_POST({ key: r.archKey, archived }));
  } catch (e) {
    b.disabled = false;
    toast(T("Could not save: ") + e.message, "error");
    return;
  }
  toast(archived ? T("Campaign archived for the whole team") : T("Campaign back in the active list"));
  buildRows();
  renderHistory();
  const nr = histRows.find(x => x.key === r.key);
  if (nr && selKey === r.key) fillDrawerHead(nr);
}
function renderResponses(rs) {
  const titles = Object.fromEntries(state.cat.prompts.map(p => [p.id, p.title]));
  let last = null,
    html = "";
  for (const r of rs) {
    if (r.prompt_id !== last) {
      html += `<p class="ptitle">${esc(titles[r.prompt_id] || r.prompt_id)}</p>`;
      last = r.prompt_id;
    }
    const ok = r.passed == null ? "–" : r.passed ? T("✔ passed") : T("✘ not passed");
    html +=
      `<details class="resp" open><summary><b>${esc(mname(r.model))}</b><span class="meta">` +
      `${esc(r.harness)}${r.repetition > 1 ? " · " + T`try ${esc(r.repetition)}` : ""}</span>` +
      `${staleTag({ stale: r.status === "success" && r.harness !== "direct" && r.tokens_estimated })}` +
      `${pill(r.status)}<span>${ok}</span>` +
      judgePill(r.judgments) +
      `<span class="meta">` +
      `${r.latency_s != null ? f(r.latency_s, 1) + " s · " : ""}${r.tokens_out != null ? esc(r.tokens_out) + " tokens" : ""}` +
      `${r.finish_reason === "length" ? T(" · cut off (context too small)") : ""}` +
      `</span></summary>` +
      (r.error ? `<p class="msg">${esc(r.error)}</p>` : "") +
      (r.checks.length
        ? `<ul>` +
          `${r.checks.map(k => `<li>${k.ok == null ? "•" : k.ok ? "✔" : "✘"} ${esc(cname(k.name))} — ${esc(k.detail)}</li>`).join("")}` +
          `</ul>`
        : "") +
      judgeSection(r.judgments) +
      answer(r.response) +
      filesView(r.files) +
      `</details>`;
  }
  $("#resp-list").innerHTML =
    judgeSummary(rs) + (html || `<div class="empty"><p>${T("No run in this campaign.")}</p></div>`);
}

// AI judge grades saved with the answers (and shared with the team, app/judge.py shared_judgments).
// The latest grade is shown in the summary line; every grade (one per judge) is in the answer.
function judgePill(js) {
  const g = (js || [])[0];
  if (!g) return "";
  return ` <span class="pill ${JUDGE_VERDICT[g.verdict] || ""}" title="${T`AI judge verdict (${esc(g.judge_label)})`}">${T`judge: ${esc(T(g.verdict))}`}</span>`;
}
function judgeSection(js) {
  return js && js.length
    ? `<div class="judge-shared"><h3>${T("AI judge")}</h3>${js.map(judgmentView).join("")}</div>`
    : "";
}
function judgeSummary(rs) {
  const n = {};
  let judged = 0;
  for (const r of rs) {
    const g = (r.judgments || [])[0];
    if (g) {
      judged++;
      n[g.verdict] = (n[g.verdict] || 0) + 1;
    }
  }
  if (!judged)
    return `<p class="mut judge-summary">${T("Not graded by an AI judge: only the automatic format checks are shown.")}</p>`;
  return (
    `<p class="mut judge-summary">${T`AI judge: ${judged} / ${rs.length} answer(s) graded · `}` +
    ["pass", "partial", "fail", "n/a"]
      .filter(k => n[k])
      .map(k => `${esc(T(k))} ${n[k]}`)
      .join(" · ") +
    "</p>"
  );
}
// Delete button of a campaign of this PC (also used by the Campaigns tab).
export function bindDeleteCampaign(scope) {
  $$(scope + " [data-delc]").forEach(
    b =>
      (b.onclick = async e => {
        e.stopPropagation();
        const id = +b.dataset.delc;
        if (
          !(await ask(
            T("Supprimer cette campagne ?"),
            T`#${id} — ${b.dataset.name}\n\nToutes ses réponses et mesures seront effacées définitivement.`,
            T("Supprimer"),
            true
          ))
        )
          return;
        try {
          await api(`/api/campaigns/${id}`, { method: "DELETE" });
        } catch (err) {
          note(T("Suppression impossible"), err.message);
          return;
        }
        if (selCamp === id) closeHistory();
        if (state.openCamp === id) {
          state.openCamp = null;
          $("#detail").classList.add("hide");
        }
        try {
          state.hist = await api("/api/durations");
        } catch {}
        if (state.curTab === "results") loadResults();
        else loadCampaigns();
      })
  );
}
export function initHistoryPage() {
  // History: open / close all answers
  $("#resp-open").onclick = () => $$("#resp-list details").forEach(d => (d.open = true));
  $("#resp-close").onclick = () => $$("#resp-list details").forEach(d => (d.open = false));

  segInit("h-source", renderHistory);
  segInit("h-arch", renderHistory);
  $("#h-search").oninput = renderHistory;
  FILTERS.forEach(
    ([id]) =>
      ($("#" + id).onchange = e => {
        e.target.toggleAttribute("data-all", !e.target.value);
        renderHistory();
      })
  );
  $("#h-reset").onclick = () => {
    $("#h-search").value = "";
    $$("#h-source button").forEach((b, i) => b.setAttribute("aria-pressed", String(i === 0)));
    FILTERS.forEach(([id]) => {
      $("#" + id).value = "";
      $("#" + id).setAttribute("data-all", "");
    });
    renderHistory();
  };
}

// Runs once, from main.js, when every module is loaded: event bindings of this file.
export function initHistory() {
  $("#team-sync").onclick = async () => {
    const b = $("#team-sync");
    b.disabled = true;
    b.textContent = T("Fetching…");
    $("#tmsg").textContent = "";
    try {
      await api("/api/team/sync", { method: "POST" });
    } catch (e) {
      $("#tmsg").textContent = T("Fetching failed: ") + e.message;
    }
    b.disabled = false;
    b.textContent = T("Fetch team results");
    loadTeam();
  };
  $("#share-all").onclick = async () => {
    const b = $("#share-all");
    b.disabled = true;
    b.textContent = T("Sending…");
    $("#rmsg").textContent = "";
    try {
      const r = await api("/api/team/share-all", { method: "POST" });
      toast(T`${r.sent} campaign${r.sent > 1 ? "s" : ""} sent to the team`);
    } catch (e) {
      $("#rmsg").textContent = T("Sending stopped: ") + e.message;
    }
    b.disabled = false;
    loadResults();
  };
  $("#hclose").onclick = closeHistory;
  $("#hdrawer-bd").onclick = closeHistory;
  document.addEventListener("keydown", e => {
    if (
      e.key === "Escape" &&
      state.curTab === "results" &&
      !$("#hdrawer").classList.contains("hide") &&
      !document.querySelector("dialog[open]")
    )
      closeHistory();
  });
}
