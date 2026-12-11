// Campaigns tab: list, live progress, global 2 s polling loop, run details.
import { state } from "../state.js";
import { $, $$, ST, api, cname, drawerFocus, drawerRestore, esc, f, mname, note, pill, staleBadge } from "../core.js";
import { loadCompare } from "./compare.js";
import { loadBoard } from "./leaderboard.js";
import { bindDeleteCampaign, loadResults } from "./history.js";
import { plan } from "./new-run.js";
import { answer, filesView } from "../render.js";
import { navLabel, show } from "../ui/router.js";

export async function loadCampaigns(list) {
  const cs = list || (await api("/api/campaigns"));
  if (state.openCamp == null && !state.detailDismissed) {
    const r = cs.find(c => c.status === "running");
    if (r) state.openCamp = r.id;
  }
  $("#ctable").innerHTML =
    "<thead>" +
    T`<tr><th>#</th><th>Nom</th><th>Date</th><th>Statut</th><th>Avancement</th><th class="n">Terminés</th><th class="n">Erreurs</th><th class="n">Contexte</th><th class="n">Threads</th><th>Prompts</th></tr>` +
    "</thead><tbody>" +
    cs
      .map(
        c =>
          `<tr class="click" data-id="${c.id}"><td>${c.id}</td><td>` +
          `${esc(c.name)}${staleBadge(c.stale_runs)}</td><td>` +
          `${esc(c.created_at.slice(0, 16).replace("T", " "))}</td>
   <td class="ws-nowrap">` +
          `${campaignPill(c)}${c.status === "running" ? stopBtn(c.id) : resumeBtn(c) + T` <button class="del" data-delc="${c.id}" data-name="${esc(c.name)}">Supprimer</button>`}` +
          `</td><td>${bar(c.counts, c.total, c.judge)}</td>
   <td class="n">` +
          `${(c.counts.success || 0) + (c.counts.error || 0)}/${c.total}</td><td class="n">` +
          `${c.counts.error || 0}</td><td class="n">` +
          `${c.config.num_ctx ?? T('<span class="mut">défaut</span>')}</td><td class="n">` +
          `${c.config.num_thread ?? '<span class="mut">auto</span>'}</td>` +
          `<td class="mut">v${esc(c.prompts_version)}</td></tr>`
      )
      .join("") +
    "</tbody>" +
    (cs.length
      ? ""
      : `<tbody><tr><td colspan="10"><div class="empty">` +
        `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">` +
        `<path d="M3 12h4l3-8 4 16 3-8h4"/></svg><p>${T("No campaign on this PC yet.")}</p>` +
        `<button class="sec" type="button" data-go="new">${T("Create a campaign")}</button></div></td></tr>` +
        `</tbody>`);
  $$("#ctable tr.click").forEach(
    tr =>
      (tr.onclick = () => {
        state.openCamp = +tr.dataset.id;
        state.detailDismissed = false;
        if ($("#detail").classList.contains("hide")) drawerFocus("#dclose");
        openDetail(state.openCamp);
      })
  );
  bindStop("#ctable");
  bindResume("#ctable");
  bindDeleteCampaign("#ctable");
  if (state.openCamp != null && $("#detail").classList.contains("hide")) openDetail(state.openCamp, true);
}
// Detail drawer (right side): closed with the × button, Esc or a click on the dark backdrop.
// Once closed by hand, it no longer reopens by itself on the running campaign (until a row is clicked).

function closeDetail() {
  const open = !$("#detail").classList.contains("hide");
  state.openCamp = null;
  state.detailDismissed = true;
  live = null;
  $("#detail").classList.add("hide");
  if (open) drawerRestore();
}

const stopping = new Set();
function stopBtn(id, label) {
  const on = stopping.has(id);
  return (
    `<button class="stop" data-cancel="${id}" ${on ? "disabled" : ""}>` +
    `${on ? T("Arrêt…") : label || T("Arrêter")}</button>`
  );
}
function bindStop(scope) {
  $$(scope + " [data-cancel]").forEach(
    b =>
      (b.onclick = async e => {
        e.stopPropagation();
        const id = +b.dataset.cancel;
        stopping.add(id);
        b.disabled = true;
        b.textContent = T("Arrêt…");
        try {
          await api(`/api/campaigns/${id}/cancel`, { method: "POST" });
        } catch (err) {
          stopping.delete(id);
          note(T("Arrêt impossible"), err.message);
        }
        tick();
      })
  );
}
// "Continue" button of a stopped campaign: runs again the stopped or failed answers (the run phase, then the AI judge
// grades what is left), or only the AI judge when every run is over but some answers are not graded.
function resumeBtn(c) {
  const kind = (c.counts.error || 0) + (c.counts.cancelled || 0) ? "retry" : c.judge && c.judge.todo ? "judge" : "";
  return kind
    ? `<button type="button" class="sec btn-s" data-resume="${c.id}" data-kind="${kind}" title="${T("Resumes the campaign where it stopped: runs again the stopped or failed answers and grades what the AI judge has left; finished answers are kept")}">${T("Continue")}</button> `
    : "";
}
function bindResume(scope) {
  $$(scope + " [data-resume]").forEach(
    b =>
      (b.onclick = async e => {
        e.stopPropagation();
        b.disabled = true;
        try {
          await api(`/api/campaigns/${b.dataset.resume}/${b.dataset.kind}`, { method: "POST" });
          tick();
        } catch (err) {
          b.disabled = false;
          note(T("Cannot continue"), err.message);
        }
      })
  );
}
export async function openDetail(id, quiet) {
  const c = await api("/api/campaigns/" + id),
    runs = await api("/api/runs?campaign_id=" + id);
  $("#detail").classList.remove("hide");
  $("#dtitle").textContent = `#${c.id} — ${c.name}`;
  const nErr = (c.counts.error || 0) + (c.counts.cancelled || 0),
    // Answers the campaign's AI judge has not graded (app closed during the judge phase, judge errors).
    nJudge = c.status !== "running" && c.judge ? c.judge.todo || 0 : 0;
  $("#dstop").innerHTML =
    c.status === "running"
      ? stopBtn(c.id, T("Arrêter la campagne"))
      : (nJudge
          ? `<button class="sec" id="rejudge" title="${T("Runs the AI judge again on the answers it has not graded; grades already given are kept (paid API: costs tokens)")}">` +
            `${nJudge > 1 ? T`Grade the ${nJudge} answers left` : T("Grade the answer left")}</button> `
          : "") +
        (nErr
          ? `<button class="sec" id="retry" title="Relance, dans cette campagne, les essais en erreur ou arrêtés ; les essais réussis sont gardés">` +
            `${nErr > 1 ? T`Relancer les ${nErr} essais en erreur` : T("Relancer l'essai en erreur")}` +
            `</button>`
          : "");
  bindStop("#dstop");
  if ($("#rejudge"))
    $("#rejudge").onclick = async () => {
      const b = $("#rejudge");
      b.disabled = true;
      try {
        await api(`/api/campaigns/${c.id}/judge`, { method: "POST" });
        openDetail(c.id);
        loadCampaigns();
      } catch (e) {
        b.disabled = false;
        b.textContent = e.message;
      }
    };
  if ($("#retry"))
    $("#retry").onclick = async () => {
      const b = $("#retry");
      b.disabled = true;
      try {
        await api(`/api/campaigns/${c.id}/retry`, { method: "POST" });
        openDetail(c.id);
        loadCampaigns();
      } catch (e) {
        b.disabled = false;
        b.textContent = e.message;
      }
    };
  // Fetched even without a campaign judge: an answer can be graded by hand from its window (any judge).
  let jd = null;
  try {
    jd = await api(`/api/campaigns/${id}/judgments`);
  } catch {}
  $("#dbar").innerHTML =
    bar(c.counts, c.total, c.judge) +
    `<p class="mut">${Object.entries(c.counts)
      .map(([k, v]) => (ST[k] || k) + " : " + v)
      .join(" · ")}</p>` +
    (jd && jd.judge
      ? `<p class="mut">${T`AI judge ${esc(jd.judge_label)}:`} ${
          ["pass", "partial", "fail", "n/a", "error"]
            .filter(k => jd.counts[k])
            .map(k => `${esc(T(k))} ${jd.counts[k]}`)
            .join(" · ") || T("nothing graded yet")
        }</p>`
      : "");
  $("#druns").innerHTML = runsTable(runs, jd);
  bindRuns("#druns");
  if (c.status === "running") {
    try {
      live = { cid: id, camp: c, data: await api(`/api/campaigns/${id}/live`), at: Date.now() };
    } catch {
      live = null;
    }
  } else {
    live = null;
  }
  renderLive();
}
let live = null,
  lastStatus = {},
  lastResults = 0;
const dur = s => {
  if (s == null) return "–";
  s = Math.max(0, Math.round(s));
  const m = Math.floor(s / 60),
    x = s % 60;
  return m ? T`${m} min ${String(x).padStart(2, "0")} s` : `${x} s`;
};
const PHASE = {
  start: () => T("Démarrage…"),
  load: r =>
    T("Chargement du modèle en mémoire…") +
    (r.phase_elapsed_s > 20 ? T(" (sans carte graphique, cela peut prendre plusieurs minutes)") : ""),
  prompt: r =>
    T("Le modèle lit le prompt et le contexte DoctoAnimo…") +
    (r.phase_elapsed_s > 30 ? T(" (étape lente sans carte graphique)") : ""),
  think: () => T("Le modèle réfléchit avant de répondre…"),
  gen: r =>
    T`Génération de la réponse : ${r.tokens} tokens` +
    (r.tokens_per_s ? T` · ${String(r.tokens_per_s).replace(".", ",")} tok/s` : ""),
  prepare: () => T("Préparation du harnais (modèle dérivé dans Ollama)…"),
  harness: r =>
    T`Harnais en cours : ${r.llm_calls ?? 0} appel(s) au modèle` +
    (r.tokens_out_harness ? T` · ${r.tokens_out_harness} tokens générés` : ""),
  checks: () => T("Contrôles automatiques…"),
};
// Global loop (every 2 s, whatever the tab): indicator, title, notification, refreshes.
let serverVersion = null; // code version the page was loaded with
export async function tick() {
  // Server restarted with other code (git pull + restart): reload the page to get the new interface.
  try {
    const h = await api("/api/health");
    if (serverVersion && h.version && h.version !== serverVersion) {
      location.reload();
      return;
    }
    serverVersion = h.version || serverVersion;
    state.launcher = h.launcher || state.launcher;
    // Old server (no version, or code on disk different from the code in memory): banner + button.
    const stale = !h.version || (h.disk_version && h.disk_version !== h.version);
    $("#stale").classList.toggle("hide", !stale);
    $("#restart").classList.toggle("hide", h.restartable === false || !h.version);
    if (stale && !h.version)
      $("#restart-msg").textContent =
        T`Cette ancienne version ne sait pas redémarrer seule : dans le terminal, ${state.launcher} stop puis ${state.launcher}`;
    else if (stale && h.restartable === false)
      $("#restart-msg").textContent =
        h.launcher === "start.bat"
          ? T("Arrêter l'application (Ctrl+C dans sa fenêtre) puis relancer start.bat.")
          : T("Application en conteneur : relancer ./start.sh (reconstruit l'image).");
  } catch {}
  let cs;
  try {
    cs = await api("/api/campaigns");
  } catch {
    return;
  }
  const run = cs.filter(c => c.status === "running");
  const busy = $("#busy");
  if (run.length) {
    const c = run[0],
      done = (c.counts.success || 0) + (c.counts.error || 0);
    busy.classList.remove("hide");
    const jg = judgePhase(c);
    busy.querySelector("span").textContent =
      (jg
        ? T`Campaign #${c.id}: AI judge ${c.judge.done}/${c.judge.total}`
        : T`Campagne #${c.id} en cours : ${done}/${c.total}`) + (run.length > 1 ? ` (+${run.length - 1})` : "");
    document.title = jg
      ? T`[judge ${c.judge.done}/${c.judge.total}] Soleur Bench`
      : T`[${done}/${c.total}] Soleur Bench`;
  } else {
    busy.classList.add("hide");
    document.title = (navLabel(state.curTab) ? navLabel(state.curTab) + " · " : "") + "Soleur Bench";
  }
  const cnt = $("#nav-count-campaigns");
  cnt.textContent = run.length;
  cnt.classList.toggle("hide", !run.length);
  for (const c of cs) {
    if (lastStatus[c.id] === "running" && c.status !== "running") {
      notifyDone(c);
      api("/api/durations")
        .then(h => {
          state.hist = h;
          plan();
        })
        .catch(() => {});
    }
    lastStatus[c.id] = c.status;
  }
  if (state.curTab === "campaigns") {
    await loadCampaigns(cs);
    if (state.openCamp) openDetail(state.openCamp, true);
  }
  if (state.curTab === "results" && run.length && Date.now() - lastResults > 6000) {
    lastResults = Date.now();
    loadResults();
  }
  if (state.curTab === "compare" && run.length && Date.now() - lastResults > 15000) {
    lastResults = Date.now();
    loadCompare();
    loadBoard();
  }
}
function notifyDone(c) {
  const body = T`Campagne #${c.id} ${c.status === "cancelled" ? T("arrêtée") : T("terminée")} : ${c.counts.success || 0} réussi(s), ${c.counts.error || 0} erreur(s).`;
  try {
    if (T("Notification") in window && Notification.permission === "granted")
      new Notification(T("Soleur Bench"), { body });
  } catch {}
}
// Live progress; the timers tick every second between two answers of the server.
export function renderLive() {
  const el = $("#dlive");
  if (!el) return;
  if (!live || live.cid !== state.openCamp) {
    el.innerHTML = "";
    return;
  }
  const d = live.data,
    c = live.camp,
    add = (Date.now() - live.at) / 1000;
  const done = (c.counts.success || 0) + (c.counts.error || 0);
  const j = d.judging,
    jLeft = j && j.phase !== "done";
  // Time left = runs (d.eta_s, 0 once they are all over) + AI judge (j.eta_s, null when never timed on this PC).
  const runsLeft = d.running.length || d.pending ? d.eta_s : 0;
  const eta =
    runsLeft == null
      ? T("estimation après le 1er essai terminé")
      : !jLeft
        ? T`reste environ ${dur(Math.max(0, runsLeft - add))}`
        : j.eta_s != null
          ? T`about ${dur(Math.max(0, runsLeft + j.eta_s - add))} left, AI judge included`
          : runsLeft
            ? T`about ${dur(Math.max(0, runsLeft - add))} left for the runs, then the AI judge (never timed on this PC)`
            : T("time left unknown: this AI judge has never graded on this PC");
  el.innerHTML =
    T`<div class="live"><div class="head"><span><b>${done}/${c.total}</b> essais terminés</span><span>${d.running.length} en cours · ${d.pending} en attente</span>` +
    (j ? `<span>${T`AI judge: <b>${j.done}/${j.total}</b> graded`}</span>` : "") +
    `<span>${eta}</span>` +
    `${d.mean_run_s != null ? T`<span class="mut">durée moyenne d'un essai : ${dur(d.mean_run_s)}</span>` : ""}` +
    `</div>` +
    (d.running.length
      ? d.running
          .map(r => {
            const rr = { ...r, phase_elapsed_s: (r.phase_elapsed_s || 0) + add };
            return (
              `<div class="lrun">` +
              `<span class="who">#${r.id} · ${esc(mname(r.model))} · ${esc(r.harness)} · ${esc(r.prompt_id)} · rép. ${r.repetition}` +
              `</span>` +
              `<span class="what">${esc((PHASE[r.phase] || PHASE.start)(rr))}</span>` +
              T`<span class="sub">depuis ${dur((r.elapsed_s || 0) + add)} · étape en cours depuis ${dur(rr.phase_elapsed_s)}` +
              (r.expected_s != null
                ? r.expected_s - ((r.elapsed_s || 0) + add) > 0
                  ? T` · fin estimée dans ~${dur(r.expected_s - ((r.elapsed_s || 0) + add))} (moyenne : ${dur(r.expected_s)} sur ${r.expected_n} essai(s))`
                  : T` · plus long que la moyenne (${dur(r.expected_s)} sur ${r.expected_n} essai(s))`
                : T(" · pas encore de durée moyenne pour cet essai sur cette machine")) +
              (r.attempt > 1 ? T` · nouvel essai ${r.attempt}/${r.max_attempts} après une erreur` : "") +
              `</span>` +
              (r.cut
                ? T`<span class="sub warn">Modèle coupé ${esc(r.cut)} fois par la fenêtre de contexte : trop petite pour ce harnais.</span>`
                : "") +
              (r.last_error
                ? T`<span class="sub s-error">Erreur de l'essai précédent : ${esc(r.last_error)}</span>`
                : "") +
              `</div>`
            );
          })
          .join("")
      : j && j.phase === "grading"
        ? ""
        : T('<div class="lrun"><span class="sub">Aucun essai en cours à cet instant.</span></div>')) +
    (j && j.phase === "waiting"
      ? `<div class="lrun"><span class="who">${T`AI judge · ${esc(j.label)}`}</span>` +
        `<span class="what">${T`Waits for the end of the runs, then grades about ${j.total} answer(s).`}</span>` +
        `<span class="sub">` +
        (j.mean_s ? T`About ${dur(j.mean_s)} per answer on this PC.` : T("No grading time measured yet on this PC.")) +
        `</span></div>`
      : "") +
    (j && j.phase === "grading"
      ? `<div class="lrun"><span class="who">${T`AI judge · ${esc(j.label)}`}</span>` +
        `<span class="what">` +
        (j.total == null || (!j.total && !j.done)
          ? T("Starting…")
          : T`Grading the answers: ${j.done}/${j.total}` + (j.current ? T` (answer #${j.current})` : "")) +
        `</span>` +
        (j.eta_s != null ? `<span class="sub">${T`about ${dur(Math.max(0, j.eta_s - add))} left for the judge`}</span>` : "") +
        (j.errors
          ? `<span class="sub s-error">` +
            T`${j.errors} answer(s) could not be graded: open them to see why and judge again.` +
            `</span>`
          : "") +
        "</div>"
      : "") +
    `</div>`;
}
export const JUDGE_VERDICT = { pass: "s-success", partial: "s-running", fail: "s-error", error: "s-error" };
// Runs of a campaign (drawer). A column empty for every run (no GPU data, no cost, single repetition…) is hidden,
// so the table usually fits the drawer without horizontal scrolling.
const nil = v => v == null || v === "";
const RUN_COLS = [
  { h: "#", td: r => r.id },
  { h: T("Model"), td: r => esc(mname(r.model)) },
  { h: T("Harness"), td: r => esc(r.harness) },
  { h: T("Prompt"), td: r => esc(r.prompt_id) },
  { h: T("Rep."), n: 1, td: r => r.repetition, hide: rs => rs.every(r => r.repetition === 1) },
  { h: T("Context"), n: 1, td: r => r.num_ctx ?? "–", hide: rs => rs.every(r => nil(r.num_ctx)) },
  { h: T("Status"), td: r => pill(r.status) },
  { h: T("Duration s"), n: 1, tip: T("Total duration of the run"), td: r => f(r.latency_s) },
  {
    h: T("1st word s"),
    n: 1,
    tip: T("Time before the first word of the answer"),
    td: r => f(r.ttft_s),
    hide: rs => rs.every(r => nil(r.ttft_s)),
  },
  {
    h: T("Tokens in / out"),
    n: 1,
    tip: T("Tokens sent to the model (context + prompt) / tokens of the answer. ~ = estimated"),
    td: r =>
      `${r.tokens_estimated ? "~" : ""}${r.tokens_in ?? "–"} / ${r.tokens_estimated ? "~" : ""}${r.tokens_out ?? "–"}`,
  },
  { h: "Tokens/s", n: 1, td: r => f(r.tokens_per_s, 1) },
  {
    h: "GPU %",
    n: 1,
    tip: T(
      "Share of the model loaded on the graphics card (measured by Ollama). 100 = all on the GPU; the rest runs on the CPU, slower."
    ),
    cls: r => (r.gpu_pct != null && r.gpu_pct < 100 ? "warn" : ""),
    td: r => r.gpu_pct ?? "–",
    hide: rs => rs.every(r => nil(r.gpu_pct)),
  },
  {
    h: T("Cost $"),
    n: 1,
    tip: T(
      "Estimated cost = input tokens × input price + output tokens × output price (config/models.yaml). 0 for a local model."
    ),
    td: r => f(r.cost_usd, 4),
    hide: rs => rs.every(r => nil(r.cost_usd) || r.cost_usd === 0),
  },
];
function runsTable(runs, jd) {
  const verdicts = jd && jd.verdicts,
    judges = (jd && jd.judges) || {};
  const cols = RUN_COLS.filter(c => !(c.hide && runs.length && c.hide(runs)));
  const th = c => `<th${c.n ? ' class="n"' : ""}${c.tip ? ` title="${esc(c.tip)}"` : ""}>${c.h}</th>`;
  const passTip = T(
    "Automatic format checks of the benchmark: ✔ all pass, ✘ at least one fails, – no automatic check. Does not judge quality."
  );
  return (
    `<thead><tr>${cols.map(th).join("")}<th title="${passTip}">${T("Checks")}</th></tr></thead><tbody>` +
    runs
      .map(
        r =>
          `<tr class="click" data-run="${r.id}">` +
          cols
            .map(
              c => `<td class="${[c.n ? "n" : "", c.cls ? c.cls(r) : ""].filter(Boolean).join(" ")}">${c.td(r)}</td>`
            )
            .join("") +
          `<td>` +
          `${r.passed == null ? "–" : r.passed ? "✔" : "✘"}${r.finish_reason === "length" ? ` <span class="warn" title="${T("Answer cut off by the context window")}">${T("cut off")}</span>` : ""}` +
          (verdicts && verdicts[r.id]
            ? ` <span class="pill ${JUDGE_VERDICT[verdicts[r.id]] || ""}" title="${T`AI judge verdict (${esc(judges[r.id] || "")}): open the answer for the scores`}">` +
              T`judge: ${esc(T(verdicts[r.id]))}` +
              `</span>`
            : "") +
          `</td></tr>`
      )
      .join("") +
    "</tbody>"
  );
}
function bindRuns(sel) {
  $$(sel + " tr.click").forEach(tr => (tr.onclick = () => showRun(+tr.dataset.run)));
}
async function showRun(id) {
  const r = await api("/api/runs/" + id);
  $("#mtitle").textContent =
    T`Essai #${r.id} — ${mname(r.model)} / ${r.harness} / ${r.prompt_id} (rép. ${r.repetition})`;
  $("#mbody").innerHTML =
    (r.error ? `<p class="msg">${esc(r.error)}</p>` : "") +
    (r.checks.length
      ? `<ul>` +
        `${r.checks.map(c => `<li>${c.ok == null ? "•" : c.ok ? "✔" : "✘"} ${esc(cname(c.name))} — ${esc(c.detail)}</li>`).join("")}` +
        `</ul>`
      : "") +
    (r.status === "success" ? '<div id="judge-box"></div>' : "") +
    T`<h2>Réponse</h2>` +
    answer(r.response) +
    filesView(r.files);
  const d = $("#modal");
  if (!d.open) d.showModal();
  d.scrollTop = 0;
  $("#mclose").focus();
  if (r.status === "success") judgeBox(r.id);
}
// AI judge (app/judge.py): a model outside the benchmark (GLM or DeepSeek, config/judge.yaml) grades this answer
// with the judge prompt of prompts/evaluation.yaml. The chosen judge is remembered on this PC.
async function judgeBox(rid, msg) {
  const el = $("#judge-box");
  if (!el) return;
  let cfg, j;
  try {
    [cfg, j] = await Promise.all([api("/api/judge"), api(`/api/runs/${rid}/judgments`)]);
  } catch (e) {
    el.innerHTML = `<h2>${T("AI judge")}</h2><p class="msg">${esc(e.message)}</p>`;
    return;
  }
  if (!cfg.judges.length) {
    el.innerHTML = `<h2>${T("AI judge")}</h2><p class="mut">${T("No judge configured (config/judge.yaml).")}</p>`;
    return;
  }
  let pick;
  try {
    pick = localStorage.getItem("judge");
  } catch {}
  if (!cfg.judges.some(x => x.id === pick)) pick = cfg.default;
  const why = j.refused[pick];
  el.innerHTML =
    `<h2>${T("AI judge")}</h2><div class="row items-center gap-8">` +
    `<label>${T("Judge")} <select id="judge-sel">` +
    `${cfg.judges.map(x => `<option value="${esc(x.id)}"${x.id === pick ? " selected" : ""}>${esc(x.label)}</option>`).join("")}` +
    `</select></label>` +
    `<button id="judge-go"${why ? " disabled" : ""} title="${T("Sends this answer to the judge (paid API: costs tokens)")}">` +
    `${j.judgments.some(x => x.judge === pick) ? T("Judge again") : T("Judge this answer")}</button>` +
    `<span id="judge-msg" class="${msg && msg.err ? "msg" : "mut"}">${esc(msg ? msg.text : "")}</span></div>` +
    (j.mode
      ? `<p class="mut my-6">` +
        `${j.mode === "harness" ? T("For this prompt the judge runs inside OpenCode and uses tools (Benchmark tab).") : T("For this prompt the judge reads the text of the answer only.")}` +
        `</p>`
      : "") +
    (why ? `<p class="mut my-6">${T`Not available with this judge: ${esc(I18N.TS(why))}.`}</p>` : "") +
    j.judgments.map(judgmentView).join("");
  $("#judge-sel").onchange = e => {
    try {
      localStorage.setItem("judge", e.target.value);
    } catch {}
    judgeBox(rid);
  };
  $("#judge-go").onclick = async () => {
    const b = $("#judge-go");
    b.disabled = true;
    $("#judge-sel").disabled = true;
    b.textContent = T("Judging…");
    $("#judge-msg").className = "mut";
    $("#judge-msg").textContent = T("can take a minute");
    let m = null;
    try {
      await api(`/api/runs/${rid}/judge`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ judge: pick }),
      });
    } catch (e) {
      m = { err: true, text: T("Judging failed: ") + e.message };
    }
    judgeBox(rid, m);
  };
}
export function judgmentView(g) {
  // Everything here comes from a model or from the database: always escaped.
  const reasons = {},
    other = [];
  for (const i of g.issues) {
    const k = i.split(":")[0].trim();
    if (g.scores.some(s => s.id === k)) (reasons[k] = reasons[k] || []).push(i.slice(i.indexOf(":") + 1).trim());
    else other.push(i);
  }
  const when = new Date(g.created_at).toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" });
  if (g.error)
    return (
      `<p class="ptitle">` +
      `${esc(g.judge_label)} · <span class="pill s-error">${T("error")}</span> <span class="mut fw-400">` +
      `${esc(when)}</span></p><p class="msg">${esc(g.error)}</p>`
    );
  return (
    `<p class="ptitle">` +
    `${esc(g.judge_label)} · <span class="pill ${JUDGE_VERDICT[g.verdict] || ""}">` +
    `${esc(T(g.verdict))}</span>` +
    ` <span class="mut fw-400">` +
    `${esc(when)} · ${g.mode === "harness" ? T("with tools (OpenCode)") : T("text only")} · $${f(g.cost_usd, 4)} · ${f(g.tokens_in, 0)} / ${f(g.tokens_out, 0)} tokens` +
    // Harness mode: number of model calls, tokens of each call in the tooltip (which step costs the most)
    (g.llm_calls
      ? ` · <span title="${esc(T("Tokens sent / generated, call by call:") + " " + (g.steps || []).map(st => `${f(st[0], 0)} / ${f(st[1], 0)}`).join(" · "))}">${T`${g.llm_calls} calls`}</span>`
      : "") +
    (g.current
      ? ""
      : ` · <span class="warn" title="${T("prompts/evaluation.yaml changed after this grade")}">${T("older criteria")}</span>`) +
    (g.answer_cut ? ` · <span class="warn">${T("answer cut (too long)")}</span>` : "") +
    "</span></p>" +
    `<div class="tw"><table><tr><th>${T("Criterion")}</th><th class="n">${T("Score /5")}</th><th>${T("Judge's reason")}</th></tr>` +
    g.scores
      .map(
        s =>
          `<tr><td title="${esc(s.id)}">${esc(s.label)}</td>` +
          // missing = the judge gave no valid score: not verified, it blocks a "pass" (app/judge.py, parse_reply)
          (s.missing
            ? `<td class="n warn" title="${T("No valid score in the judge's reply: this criterion was not verified")}">${T("not scored")}</td>`
            : `<td class="n ${s.score != null && s.score <= 2 ? "s-error" : ""}">${s.score ?? "–"}</td>`) +
          `<td>${esc((reasons[s.id] || []).join(" · "))}</td></tr>`
      )
      .join("") +
    "</table></div>" +
    (other.length ? `<ul>${other.map(o => `<li>${esc(o)}</li>`).join("")}</ul>` : "")
  );
}
// Stacked progress bar of a campaign: done / error / running / pending / cancelled, then the AI judge
// (graded / to grade) when the campaign has one: the bar is only full once the judge has finished too.
export function bar(c, total, j) {
  const col = {
    success: "var(--success)",
    error: "var(--danger)",
    running: "var(--info)",
    pending: "var(--text-3)",
    cancelled: "var(--border-strong)",
  };
  const jt = j && j.total ? j.total : 0,
    all = total + jt || 1;
  const segs = ["success", "error", "running", "pending", "cancelled"].map(s => [c[s], col[s], `${ST[s]} : ${c[s]}`]);
  if (jt)
    segs.push(
      [j.done, "var(--accent)", T`AI judge: ${j.done} graded`],
      [jt - j.done, "var(--accent-soft)", T`AI judge: ${jt - j.done} to grade`]
    );
  return (
    `<div class="bar">` +
    segs
      .filter(([n]) => n > 0)
      .map(([n, color, tip]) => `<i style="width:${(100 * n) / all}%;background:${color}" title="${esc(tip)}"></i>`)
      .join("") +
    `</div>`
  );
}
// The campaign's runs are finished and its AI judge is grading the answers.
export const judgePhase = c => c.status === "running" && c.judge && c.judge.phase === "grading";
// Status pill of a campaign: "AI judge" while the judge grades (the runs are over but the campaign is not).
export const campaignPill = c =>
  judgePhase(c) ? `<span class="pill s-running">${T("AI judge grading")}</span>` : pill(c.status);

// Runs once, from main.js, when every module is loaded: event bindings of this file.
export function initCampaigns() {
  // Run detail window (opened from Campaigns and History)
  $("#mclose").onclick = () => $("#modal").close();
  $("#modal").addEventListener("click", e => {
    if (e.target === $("#modal")) $("#modal").close();
  }); // click outside closes

  // Top bar: "campaign running" pill opens the Campaigns tab
  $("#busy").onclick = () => show("campaigns");
  $("#dclose").onclick = closeDetail;
  $("#detail-bd").onclick = closeDetail;
  document.addEventListener("keydown", e => {
    if (
      e.key === "Escape" &&
      state.curTab === "campaigns" &&
      !$("#detail").classList.contains("hide") &&
      !document.querySelector("dialog[open]")
    )
      closeDetail();
  });
  $("#restart").onclick = async () => {
    const b = $("#restart");
    b.disabled = true;
    b.textContent = T("Redémarrage…");
    $("#restart-msg").textContent = "";
    try {
      await api("/api/restart", { method: "POST" });
    } catch (e) {
      $("#restart-msg").textContent = e.message;
      b.disabled = false;
      b.textContent = T("Redémarrer maintenant");
    }
  };
}
