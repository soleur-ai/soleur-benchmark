// Compare tab: the 4 tabs (Answers, Leaderboard, Analysis, Criteria) and the Answers view (one instruction,
// the chosen models side by side, LMArena style). Leaderboard and the judge analyses: leaderboard.js; Hardware and
// Failures: compare.js; Criteria: criteria.js.
import { state } from "../state.js";
import { $, $$, JSON_POST, api, cname, esc } from "../core.js";
import { toast } from "../ui/toast.js";
import { DSHORT, loadCompare, renderFailures, renderHardware, sum } from "./compare.js";
import { loadCriteria } from "./criteria.js";
import { loadBoard } from "./leaderboard.js";
import { answer, filesView } from "../render.js";
import { JUDGE_VERDICT, judgmentView } from "./campaigns.js";
import { bindNoteBoxes, loadNotes, noteBox } from "../ui/notes.js";

// ---------- Compare: Answers tab (one instruction, answers side by side) ----------
// ---------- Comparer (vue simple) ----------
let scRuns = [],
  scBench = null,
  scFb = [], // team feedback on the answers of this instruction (/api/reviews, criterion "feedback")
  scNotes = [], // team notes on a model or a judge (/api/notes), shown in each answer column
  scOpenNotes = new Set(), // note blocks kept open when the columns are drawn again
  scWant = null; // {prompt, model, harness} asked by openAnswers() (Leaderboard details)
// Team feedback = a manual review with no verdict, shared with the team like the other reviews (avis/ on the
// resultats branch): one comment per person for each instruction × model × harness × machine.
export const FEEDBACK = "feedback";
const scKey = r => `${r.model}|${r.harness}|${r.pc}`;
export const scModel = id => {
  const m = (state.cat.models || []).find(x => x.id === id);
  return m ? m.label.replace(/\s*\(.*\)\s*$/, "") : id;
};
const scHarn = id =>
  id === "direct"
    ? T("sans harnais")
    : T("avec ") + ((state.cat.harnesses || []).find(h => h.id === id) || { label: id }).label;
export const scDur = s =>
  s == null
    ? "–"
    : s < 60
      ? `${Math.round(s)} s`
      : T`${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s`;
let scCamps = [];
async function loadSimple() {
  if (!$("#sc-prompt").options.length) {
    $("#sc-prompt").innerHTML = state.cat.prompts
      .map(p => `<option value="${esc(p.id)}">${esc((DSHORT[p.domain] || p.domain) + " — " + p.title)}</option>`)
      .join("");
    $("#sc-prompt").onchange = () => {
      state.scRep = {};
      loadPrompt();
    };
    $("#sc-pc").onchange = $("#sc-harn").onchange = () => {
      state.scRep = {};
      loadPrompt();
    };
  }
  if (scWant && [...$("#sc-prompt").options].some(o => o.value === scWant.prompt)) {
    $("#sc-prompt").value = scWant.prompt;
    $("#sc-pc").value = $("#sc-harn").value = "";
  }
  try {
    scCamps = await api("/api/compare/campaigns");
  } catch {
    scCamps = [];
  }
  loadPrompt();
}
async function loadPrompt() {
  const pid = $("#sc-prompt").value;
  try {
    scBench = scBench || (await api("/api/benchmark"));
  } catch {}
  const pr = (scBench?.prompts || []).find(p => p.id === pid);
  $("#sc-ptext").textContent = pr ? pr.prompt.trim() : "";
  let rs;
  try {
    [rs, scFb, scNotes] = await Promise.all([
      api("/api/compare/responses?prompt_id=" + encodeURIComponent(pid)),
      api("/api/reviews?prompt_id=" + encodeURIComponent(pid))
        .then(d => d.reviews.filter(x => x.criterion === FEEDBACK && x.comment))
        .catch(() => []),
      loadNotes()
        .then(d => d.notes || [])
        .catch(() => []),
    ]);
  } catch (e) {
    $("#sc-msg").textContent = e.message;
    return;
  }
  if (pid !== $("#sc-prompt").value) return; // another instruction was picked in the meantime
  // Runs made with these instructions (same version), without the runs "to redo" (old OpenCode); a
  // campaign shared twice counts once (list deduplicated by /api/compare/campaigns).
  const ok = new Set(scCamps.map(c => c.key));
  scRuns = rs
    .filter(r => !r.stale && r.version === state.cat.prompts_version && (!ok.size || ok.has(r.campaign_key)))
    .sort(
      (a, b) => String(a.date || "").localeCompare(String(b.date || "")) || (a.repetition || 0) - (b.repetition || 0)
    );
  // Machine / Harness filters: options come from the runs of this instruction; the choice is kept when still available.
  const fill = (sel, opts) => {
    const cur = sel.value;
    sel.innerHTML =
      `<option value="">${T("all")}</option>` +
      opts.map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join("");
    if (opts.some(o => o[0] === cur)) sel.value = cur;
  };
  const uniq = (f, l) => [...new Map(scRuns.map(r => [f(r), l(r)])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
  fill(
    $("#sc-pc"),
    uniq(
      r => r.pc,
      r => scMach(r.machine || r.pc)
    )
  );
  fill(
    $("#sc-harn"),
    uniq(
      r => r.harness,
      r => (r.harness === "direct" ? T("No harness") : scHarn(r.harness))
    )
  );
  const shown = scRuns.filter(
    r =>
      (!$("#sc-pc").value || r.pc === $("#sc-pc").value) && (!$("#sc-harn").value || r.harness === $("#sc-harn").value)
  );
  const multiPC = new Set(shown.map(r => r.pc)).size > 1,
    seen = new Map();
  for (const r of shown) if (!seen.has(scKey(r))) seen.set(scKey(r), r);
  const combos = [...seen.values()].sort(
    (a, b) =>
      (a.harness !== "direct") - (b.harness !== "direct") ||
      scModel(a.model).localeCompare(scModel(b.model)) ||
      a.harness.localeCompare(b.harness)
  );
  const keys = combos.map(scKey);
  // Keep the previous selection if these models answered; else 3 different models, without harness first.
  // Opened from the Leaderboard details: that model (every machine where it answered) first.
  if (scWant) {
    const w = scWant;
    scWant = null;
    const pick = keys.filter(k => k.startsWith(w.model + "|" + w.harness + "|"));
    if (pick.length) scSel = [...pick, ...scSel.filter(k => keys.includes(k) && !pick.includes(k))].slice(0, 3);
  }
  scSel = scSel.filter(k => keys.includes(k));
  if (!scSel.length) {
    // By default: the machine with the most answers (fair comparison), then different models.
    const per = {};
    combos.forEach(r => (per[r.pc] = (per[r.pc] || 0) + 1));
    const main = Object.keys(per).sort((a, b) => per[b] - per[a])[0];
    for (const k of keys.filter(k => k.endsWith("|" + main))) {
      if (scSel.length >= 3) break;
      if (!scSel.some(x => x.split("|")[0] === k.split("|")[0])) scSel.push(k);
    }
  }
  scMulti = multiPC;
  scCombos = combos;
  renderChips();
  const nm = new Set(combos.map(r => r.model)).size;
  $("#sc-pinfo").textContent = combos.length
    ? T`${nm} modèle${nm > 1 ? T("s ont") : " a"} répondu à cette consigne (${combos.length} combinaison${combos.length > 1 ? "s" : ""} modèle + harnais${multiPC ? T(", sur plusieurs machines : comparez de préférence sur la même") : ""}).`
    : "";
  $("#sc-msg").textContent = combos.length
    ? ""
    : T(
        "Aucun modèle n'a encore répondu à cette consigne (avec la version actuelle des consignes). Lancez une campagne (onglet Nouvelle campagne)."
      );
  renderSimple();
}
let scSel = [],
  scMulti = false,
  scCombos = [];
// Short names: "Gemma 4 E4B + OpenCode", short machine name ("RTX 4060", "CPU i5-1335U") when there are several.
const scMach = m =>
  String(m || "")
    .replace(/\s+\d+\s*(Go|GB)$/, "")
    .replace(/\s*Laptop GPU/i, "")
    .replace(/^(sans|no) GPU\s*·\s*/, "CPU ");
const scShort = r =>
  scModel(r.model) +
  (r.harness === "direct"
    ? ""
    : " + " + ((state.cat.harnesses || []).find(h => h.id === r.harness) || { label: r.harness }).label);
// Chosen models as removable chips, plus a "+ Add a model" menu listing the others that answered.
function renderChips() {
  const label = r => scShort(r) + (scMulti ? " · " + scMach(r.machine || r.pc) : "");
  const chosen = scCombos.filter(r => scSel.includes(scKey(r))),
    others = scCombos.filter(r => !scSel.includes(scKey(r)));
  $("#sc-chips").innerHTML =
    chosen
      .map(
        r =>
          `<span class="mchip" title="${esc(scModel(r.model) + " · " + scHarn(r.harness) + " · " + (r.machine || r.pc))}">` +
          `${esc(label(r))}` +
          `<button type="button" class="mchip-x" data-rm="${esc(scKey(r))}" aria-label="${T`Remove ${esc(label(r))}`}">✕</button>` +
          `</span>`
      )
      .join("") +
    (others.length
      ? `<details class="madd"><summary class="mchip add">${T`+ Add a model · ${scCombos.length} answered`}</summary>` +
        `<div class="madd-menu">` +
        `${others.map(r => `<button type="button" data-add="${esc(scKey(r))}">${esc(label(r))}</button>`).join("")}` +
        `</div></details>`
      : "");
  $$("#sc-chips [data-rm]").forEach(
    b =>
      (b.onclick = () => {
        scSel = scSel.filter(x => x !== b.dataset.rm);
        renderChips();
        renderSimple();
      })
  );
  $$("#sc-chips [data-add]").forEach(
    b =>
      (b.onclick = () => {
        scSel = [...scSel, b.dataset.add];
        renderChips();
        renderSimple();
      })
  );
}
// A note block on the model itself or on one judge, collapsed under the model name / after its grade.
const noteCount = (scope, target) => scNotes.filter(n => n.scope === scope && n.target === target && n.comment).length;
function noteDetails(scope, target, title, placeholder, idSuffix) {
  const key = `${scope}|${target}`;
  return (
    `<details class="ac-note" data-note-key="${esc(key)}"${scOpenNotes.has(key) ? " open" : ""}>` +
    `<summary>${esc(title)}${noteCount(scope, target) ? ` · ${noteCount(scope, target)}` : ""}</summary>` +
    noteBox(scope, target, scNotes, { title: false, placeholder, idSuffix }) +
    `</details>`
  );
}
// One column per chosen model: header (name, verdict, time, tokens, cost, run picker), answer, automatic checks.
function renderSimple() {
  scOpenNotes = new Set($$("#sc-cols details.ac-note[open]").map(d => d.dataset.noteKey).filter(Boolean));
  const order = scCombos.map(scKey),
    cols = scSel.slice().sort((a, b) => order.indexOf(a) - order.indexOf(b));
  const box = $("#sc-cols");
  box.style.setProperty("--n", Math.max(1, cols.length));
  box.innerHTML =
    cols
      .map(key => {
        const runs = scRuns.filter(r => scKey(r) === key);
        if (!runs.length) return "";
        const k = Math.min(state.scRep[key] || 0, runs.length - 1),
          r = runs[k],
          m = (state.cat.models || []).find(x => x.id === r.model) || {};
        const maker = (String(m.label || "").match(/\((.*?)[,)]/) || [])[1] || "";
        const verdict =
          r.passed === 1 || r.passed === true
            ? `<span class="pill s-success">${T("Passed")}</span>`
            : r.passed === 0 || r.passed === false
              ? `<span class="pill s-error">${T("Failed")}</span>`
              : `<span class="pill">${T("To grade by hand")}</span>`;
        const cost =
          m.cloud || (r.cost_usd || 0) > 0
            ? `$${(r.cost_usd || 0).toLocaleString("en-US", { maximumFractionDigits: 4 })}`
            : T("Free");
        const checks = (r.checks || []).filter(c => c.ok != null),
          grades = r.judgments || [];
        // AI judge: verdict and mean score of the latest grade in the header, every grade (one per judge) below.
        const judge = r.judge
          ? `<span class="pill ${JUDGE_VERDICT[r.judge.verdict] || ""}" title="${esc(T`AI judge verdict (${r.judge.label})`)}">` +
            `${T`judge: ${esc(T(r.judge.verdict))}`}${r.judge.score != null ? ` · ${esc(String(r.judge.score))}/5` : ""}</span>`
          : `<span class="pill" title="${T("No AI judge grade for this answer")}">${T("Not judged")}</span>`;
        return (
          `<article class="ac">` +
          `<header class="ac-head"><div class="ac-title"><b>${esc(scModel(r.model))}</b>` +
          `<span>` +
          `${esc([maker, r.harness === "direct" ? T("no harness") : scHarn(r.harness), scMach(r.machine || r.pc)].filter(Boolean).join(" · "))}` +
          `</span></div>` +
          `<div class="ac-meta">${verdict}${judge}<span class="chip-m" title="${T("Total time to get the answer")}">` +
          `${esc(scDur(r.latency_s))}</span>` +
          `${r.tokens_out != null ? `<span class="chip-m" title="${T("Tokens of the answer")}">${esc(r.tokens_out.toLocaleString("en-US"))} tokens</span>` : ""}` +
          `<span class="chip-m" title="${T("Estimated cost of this run")}">${esc(cost)}</span></div>` +
          (runs.length > 1
            ? `<div class="ac-reps"><span>${T("Run")}</span>` +
              `${runs.map((_, n) => `<button type="button" class="${n === k ? "on" : ""}" data-col="${esc(key)}" data-rep="${n}" aria-pressed="${n === k}">${n + 1}</button>`).join("")}` +
              `</div>`
            : "") +
          `</header>` +
          noteDetails(
            "model",
            r.model,
            T("Team notes about this model"),
            T("What do you think of this model? Everyone in the team sees it."),
            key
          ) +
          `<div class="ac-body">${answer(r.response)}${filesView(r.files)}</div>` +
          (checks.length
            ? `<footer class="ac-foot"><p>${T("Automatic checks")}</p><ul>` +
              `${checks.map(c => `<li class="${c.ok ? "ok" : "ko"}">${c.ok ? "✔" : "✘"} ${esc(cname(c.name))}${c.detail ? ` · ${esc(c.detail)}` : ""}</li>`).join("")}` +
              `</ul></footer>`
            : "") +
          (grades.length
            ? `<footer class="ac-foot ac-judge"><p>${T("AI judge")}</p>` +
              grades
                .map(
                  g =>
                    judgmentView(g) +
                    (g.judge && g.judge !== "?"
                      ? noteDetails(
                          "judge",
                          g.judge,
                          T("Team notes about this judge"),
                          T("What is good or wrong with this judge? Everyone in the team sees it."),
                          key + "|" + g.judge
                        )
                      : "")
                )
                .join("") +
              `</footer>`
            : "") +
          feedbackBox(r, key) +
          `</article>`
        );
      })
      .join("") ||
    (scCombos.length
      ? `<div class="panel sc-empty"><div class="empty"><p>${T("Pick at least one model above.")}</p></div></div>`
      : `<div class="panel sc-empty"><div class="empty">` +
        `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">` +
        `<rect x="3" y="4" width="7" height="16" rx="1.5"/>` +
        `<rect x="14" y="4" width="7" height="16" rx="1.5"/>` +
        `</svg>
      <p>${T("No answer to compare for this instruction yet. Launch a campaign with it, then come back here.")}</p>` +
        `<button class="sec" type="button" data-go="new">${T("New campaign")}</button></div></div>`);
  $$("#sc-cols [data-rep]").forEach(
    b =>
      (b.onclick = () => {
        state.scRep[b.dataset.col] = +b.dataset.rep;
        renderSimple();
      })
  );
  $$("#sc-cols [data-fbsave]").forEach(b => (b.onclick = () => saveFeedback(b.dataset.fbsave)));
  bindNoteBoxes($("#sc-cols"), async () => {
    try {
      scNotes = (await loadNotes()).notes || [];
    } catch {}
    renderSimple();
  });
}

// ---------- Team feedback, under the AI judge's reasons ----------
const fbOf = r => scFb.filter(x => x.model === r.model && x.harness === r.harness && x.pc === r.pc);
function feedbackBox(r, key) {
  const fb = fbOf(r),
    mine = fb.find(x => x.mine),
    others = fb.filter(x => !x.mine);
  const when = at => (at ? new Date(at).toLocaleDateString(undefined, { dateStyle: "medium" }) : "");
  return (
    `<footer class="ac-foot ac-fb"><p>${T("Team feedback")}${fb.length ? ` · ${fb.length}` : ""}</p>` +
    others
      .map(
        x =>
          `<div class="fb-item"><div class="fb-who"><b>${esc(x.author)}</b><span>${esc(when(x.updated_at))}</span></div>` +
          `<p>${esc(x.comment)}</p></div>`
      )
      .join("") +
    `<label class="fb-label" for="fb-${esc(key)}">${mine ? T("Your feedback") : T("Add your feedback")}</label>` +
    `<textarea id="fb-${esc(key)}" class="fb-text" rows="3" maxlength="2000" data-fb="${esc(key)}" ` +
    `placeholder="${T("What is good or wrong in this answer, do you agree with the judge? Everyone in the team sees it.")}">` +
    `${esc(mine?.comment || "")}</textarea>` +
    `<div class="fb-acts"><button type="button" class="sec btn-s" data-fbsave="${esc(key)}">${T("Save")}</button>` +
    `<span class="mut">${T("Shared with the team on GitHub. Empty it to delete it.")}</span></div></footer>`
  );
}
async function saveFeedback(key) {
  const r = scRuns.find(x => scKey(x) === key),
    box = document.getElementById("fb-" + key);
  if (!r || !box) return;
  try {
    const d = await api(
      "/api/reviews",
      JSON_POST({
        prompt_id: r.prompt_id,
        model: r.model,
        harness: r.harness,
        pc: r.pc,
        criterion: FEEDBACK,
        verdict: null,
        comment: box.value.trim(),
      })
    );
    scFb = d.reviews.filter(x => x.criterion === FEEDBACK && x.comment);
    // Sharing turned off or GitHub not ready: saved on this PC only, say so (it is sent at the next share).
    const off = d.share && d.share.available;
    toast(
      off
        ? T("Saved on this PC only (not shared: ") + off + ")"
        : box.value.trim()
          ? T("Feedback saved, shared with the team")
          : T("Feedback deleted"),
      off ? "" : "ok"
    );
    renderSimple();
  } catch (e) {
    toast(T("Feedback not saved: ") + e.message, "ko");
  }
}

// Leaderboard details > "Answers": this instruction, with this model's answers first.
export function openAnswers(prompt, model, harness) {
  scWant = { prompt, model, harness };
  showCompareTab("answers");
}
// ---------- The 4 tabs of Compare ----------
// Analysis has its own row of sub-tabs (#nav-analysis). Hardware and Failures also show the run filters (#c-adv).
const SUBS = ["judges", "doms", "crits", "hard", "value", "hw", "fail"];
export let cTab = "answers";
let loaded = false,
  advLoaded = false,
  lastSub = "judges";
function setCtab(t) {
  cTab = t;
  $$(".compare [data-ctab]").forEach(b => b.setAttribute("aria-selected", b.dataset.ctab === t ? "true" : "false"));
  $("#c-answers").classList.toggle("hide", t !== "answers");
  $("#c-board").classList.toggle("hide", t !== "board");
  $("#c-analysis").classList.toggle("hide", t !== "analysis");
  $("#c-criteria").classList.toggle("hide", t !== "criteria");
}
export function showCompareTab(t) {
  setCtab(t);
  if (t === "answers") {
    loadSimple();
    return;
  }
  if (!loaded) {
    loaded = true;
    loadCriteria().then(loadBoard); // department labels first
  }
  if (t === "analysis") showSub(lastSub);
}
export function showSub(s) {
  lastSub = s;
  $$("#nav-analysis [data-sub]").forEach(b => {
    const on = b.dataset.sub === s;
    b.classList.toggle("on", on);
    b.setAttribute("aria-selected", on);
  });
  SUBS.forEach(x => $("#sub-" + x).classList.toggle("hide", x !== s));
  const adv = s === "hw" || s === "fail";
  $("#c-adv").classList.toggle("hide", !adv);
  if (adv && !advLoaded) {
    advLoaded = true;
    loadCompare();
  } else if (sum && s === "hw") renderHardware();
  else if (sum && s === "fail") renderFailures();
}

// Runs once, from main.js, when every module is loaded: event bindings of this file.
export function initCompareSimple() {
  $$(".compare [data-ctab]").forEach(b => (b.onclick = () => showCompareTab(b.dataset.ctab)));
  $$("#nav-analysis [data-sub]").forEach(b => (b.onclick = () => showSub(b.dataset.sub)));
}
