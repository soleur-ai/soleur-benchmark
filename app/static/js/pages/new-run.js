// New campaign tab: options to pick (models, harnesses, prompts), settings, presets, summary card and launch.
import { state } from "../state.js";
import { $, $$, api, esc, gb, mname, sel, usd } from "../core.js";
import { openDetail } from "./campaigns.js";
import { show } from "../ui/router.js";
import { toast } from "../ui/toast.js";

// durations of past runs on this PC (/api/durations), for the time estimate
let cloudT,
  cloudN = 0, // cloud model search: typing delay timer, and request counter (latest answer wins)
  cloudKeys = []; // key variables (key_env) of the providers with no key, from the last /api/cloud/search answer

const DOMAIN = {
  engineering: T("Engineering"),
  marketing: T("Marketing"),
  legal: T("Legal"),
  finance: T("Finance"),
  operations: T("Operations"),
  product: T("Product"),
  sales: T("Sales"),
  support: T("Support"),
};

// Expected duration of one run: same model × harness × prompt, else same model × harness (same rule as the server).
function expected(m, h, p) {
  let same = state.hist.filter(x => x.model === m && x.harness === h && x.prompt_id === p);
  if (!same.length) same = state.hist.filter(x => x.model === m && x.harness === h);
  const n = same.reduce((a, x) => a + x.n, 0);
  return n ? same.reduce((a, x) => a + x.mean_s * x.n, 0) / n : null;
}
function fmtDuration(s) {
  s = Math.max(60, Math.round(s));
  const h = Math.floor(s / 3600),
    m = Math.round((s % 3600) / 60);
  return h ? `${h} h ${String(m).padStart(2, "0")}` : `${m} min`;
}
const runCount = () => sel("m").length * sel("h").length * sel("p").length * Math.max(1, +$("#reps").value || 1);

// ---------- Selection tables (one row per model, harness or prompt) ----------
// `cells` are HTML strings: callers escape every value they put in them.
function tableRow({ group, value, cells, checked, disabled }) {
  return (
    `<label class="tr${disabled ? " off" : ""}" title="${esc(value)}">` +
    `<input class="cb" type="checkbox" name="${group}" value="${esc(value)}"${checked ? " checked" : ""}${disabled ? " disabled" : ""}>` +
    cells.join("") +
    `</label>`
  );
}
// Price of a cloud model (price_in/price_out of /api/catalog): null when not published.
const priceTxt = (pin, pout) => (pin != null && pout != null ? T`${usd(pin)} / ${usd(pout)} per M tokens` : null);
function modelRow(m) {
  // "Gemma 4 E4B (Google, Apache 2.0)" -> name "Gemma 4 E4B", maker "Google · Apache 2.0"
  const [, name = m.label || m.id, maker = ""] = String(m.label || m.id).match(/^(.*?)\s*\((.*)\)\s*$/) || [];
  const missing = m.installed === false;
  // Cloud row: "OpenRouter · $0.15 / $0.60 per M tokens · added by search" (whole text in the title when cut).
  const cloudTxt = [
    m.provider || T("Cloud"),
    m.price_unknown ? T("price not published") : priceTxt(m.price_in, m.price_out) || T("paid"),
    m.user_added ? T("added by search") : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const who = missing
    ? `<span class="dim warn" title="ollama pull ${esc(m.id)}">${T("Not downloaded")}</span>`
    : m.cloud
      ? `<span class="dim" title="${esc(cloudTxt)}">${esc(cloudTxt)}</span>`
      :`<span class="dim">${esc(maker.replace(/,\s*/, " · ") || mname(m.id))}</span>`;
  return tableRow({
    group: "m",
    value: m.id,
    disabled: missing,
    checked: !missing && !m.discovered && !m.cloud,
    cells: [
      `<span class="name">${esc(name)}</span>`,
      who,
      `<span class="num">${m.size_bytes ? esc(gb(m.size_bytes)) : "–"}</span>`,
      `<span class="num">${esc(m.parameter_size || "–")}</span>`,
    ],
  });
}
function harnessRow(h) {
  const off = h.available === false;
  const what =
    h.id === "direct"
      ? T("The model alone, without tools")
      : T("Agent with tools") + (h.min_ctx ? T` · needs ${h.min_ctx.toLocaleString("en-US")} tokens of context` : "");
  return tableRow({
    group: "h",
    value: h.id,
    disabled: off,
    checked: h.id === "direct",
    cells: [
      `<span class="name">${esc(h.label)}</span>`,
      `<span class="dim">${esc(what)}</span>`,
      off
        ? `<span class="state">${T("Not installed")} · <a href="#/harnesses" data-go="harnesses">${T("Install")}</a></span>`
        : `<span class="state ready">${T("Ready")}</span>`,
    ],
  });
}
const promptRow = p =>
  tableRow({
    group: "p",
    value: p.id,
    checked: true,
    cells: [
      // Title and "chained" mark in one cell: the row is a 4-column grid, a 5th item pushed every cell to the right.
      `<span class="name">${esc(p.title)}` +
        (p.depends_on
          ? ` <span class="chain-mark" title="${T("Uses the answer to another prompt")}">${T("chained")}</span>`
          : "") +
        `</span>`,
      `<span class="dim">${esc(p.technique || "–")}</span>`,
      `<span class="num" data-checks="${esc(p.id)}">–</span>`,
    ],
  });
// Prompts grouped by department, in benchmark order (as in the Benchmark tab). The box of a department row ticks or
// unticks all its prompts.
function renderPrompts() {
  const ps = state.cat.prompts,
    depts = [...new Set(ps.map(p => p.domain))];
  $("#prompts").innerHTML = depts
    .map(d => {
      const name = DOMAIN[d] || d,
        rows = ps.filter(p => p.domain === d);
      return (
        `<label class="tr grp"><input class="cb" type="checkbox" name="pdept" value="${esc(d)}" ` +
        `aria-label="${esc(T`Select every ${name} prompt`)}"><span>${esc(name)}</span><span></span>` +
        `<span class="num">${rows.length}</span></label>` +
        rows.map(promptRow).join("")
      );
    })
    .join("");
}
const deptInputs = d => promptInputs().filter(x => (state.cat.prompts.find(p => p.id === x.value) || {}).domain === d);

export function renderModels() {
  const keep = $$("input[name=m]").length ? new Set(sel("m")) : null; // keep the user's choice when the list is redrawn
  const local = state.cat.models.filter(m => !m.cloud),
    cloud = state.cat.models.filter(m => m.cloud);
  const others = local.filter(m => m.discovered);
  $("#models").innerHTML =
    local
      .filter(m => !m.discovered)
      .map(modelRow)
      .join("") +
    (others.length
      ? `<div class="tr grp"><span></span><span>${T("Other models installed in Ollama")}</span></div>` +
        others.map(modelRow).join("")
      : "");
  // Models added by search whose key is not in .env: hidden by the server, counted here so Add is never a dead end.
  const hidden = (state.cat.hidden_cloud || [])
    .map(
      h =>
        `<p class="tbl-note">${T`${esc(h.count)} ${esc(h.provider)} model(s) added, hidden until <code>${esc(h.key_env)}</code> is in <code>.env</code> and the app is restarted.`}</p>`
    )
    .join("");
  $("#models-cloud").innerHTML =
    (cloud.length
      ? `<p class="tbl-note">${T("Never checked by default: every run uses paid tokens.")}</p>` + cloud.map(modelRow).join("")
      : `<p class="tbl-note" id="cloud-none">${noCloudTxt()}</p>`) +
    hidden;
  if (keep)
    $$("input[name=m]").forEach(x => {
      if (!x.disabled) x.checked = keep.has(x.value);
    });
}
function renderHarnesses() {
  // Harnesses not installed on this PC are folded under one row, so the table shows first what can be used.
  const ready = state.cat.harnesses.filter(h => h.available !== false),
    off = state.cat.harnesses.filter(h => h.available === false);
  $("#harnesses").innerHTML =
    ready.map(harnessRow).join("") +
    (off.length
      ? `<button class="tbl-more" type="button" id="h-more" aria-expanded="false" aria-controls="h-off">${showOff(off.length)}</button>` +
        `<div id="h-off" hidden>${off.map(harnessRow).join("")}</div>`
      : "");
  const more = $("#h-more");
  if (more)
    more.onclick = () => {
      const open = more.getAttribute("aria-expanded") !== "true";
      more.setAttribute("aria-expanded", open);
      $("#h-off").hidden = !open;
      more.textContent = open ? T("Hide the harnesses not installed") : showOff(off.length);
    };
}
const showOff = n =>
  n > 1 ? T`Show ${n} harnesses not installed on this PC` : T`Show ${n} harness not installed on this PC`;
// "Select all" box of a table header: checked, empty, or "–" when only part of the rows is selected.
function syncAll(box, inputs) {
  const on = inputs.filter(x => x.checked).length;
  box.checked = inputs.length > 0 && on === inputs.length;
  box.indeterminate = on > 0 && on < inputs.length;
}
const localModelInputs = () => $$("#models input[name=m]:not(:disabled)");
const promptInputs = () => $$("#prompts input[name=p]");

export function modelsWarn() {
  const miss = state.cat.models.filter(m => m.installed === false && !m.discovered).map(m => m.id);
  const down = state.cat.models.some(m => m.api === "ollama" && m.installed === null);
  $("#models-warn").textContent = down
    ? T`Ollama ne répond pas : lancez-le (ollama serve) ou relancez ${state.launcher}, puis rechargez la page.`
    : miss.length
      ? T`Modèle(s) du benchmark non téléchargé(s) sur cette machine : ${miss.join(", ")}. ` +
        T`Relancez ${state.launcher} (il propose de les télécharger) ou tapez : ${miss.map(m => T("ollama pull ") + m).join(" ; ")}, puis rechargez la page.`
      : "";
}

// No cloud model on this PC: which key to add. The key names come from the server (key_env of each provider, known
// after the first search: the search box below lists the providers and their key either way).
function noCloudTxt() {
  if (!cloudKeys.length)
    return T("No cloud model yet: add a provider's API key to <code>.env</code>, then restart the app. The search below lists each provider and its key.");
  const keys = cloudKeys.map(k => `<code>${esc(k)}</code>`).join(T(" or "));
  return T`No cloud model yet: add ${keys} to <code>.env</code>, then restart the app. You can already browse the catalog below.`;
}

// ---------- Cloud model search (app catalog + each provider's live list) ----------
// One status line per provider: name · source of the list · key state (word + colour).
function providerStatus(p) {
  const name = `<b>${esc(p.provider)}</b>`;
  if (!p.key)
    return (
      `<div>${name} · ${p.live ? T("live list") : T("app catalog")} · <span class="warn">${T("no key:")}</span> ` +
      `${T`add <code>${esc(p.key_env || "?")}</code> to <code>.env</code>, then restart the app, to run these models`}</div>`
    );
  return p.live
    ? `<div>${name} · ${T("live list")} · <span class="ok">${T("key set")}</span></div>`
    : `<div>${name} · ${T("app catalog")} · <span class="warn">${T`live list unavailable (${esc(p.error || "?")})`}</span></div>`;
}
async function cloudSearch() {
  const q = $("#cloud-q").value.trim(),
    n = ++cloudN;
  let r;
  try {
    r = await api("/api/cloud/search?q=" + encodeURIComponent(q));
  } catch (e) {
    $("#cloud-st").textContent = e.message;
    return;
  }
  if (n !== cloudN) return; // a newer keystroke already started another search
  cloudKeys = (r.providers || []).filter(p => !p.key && p.key_env).map(p => p.key_env);
  if ($("#cloud-none")) $("#cloud-none").innerHTML = noCloudTxt();
  const nb =
    T`${r.total} result${r.total > 1 ? "s" : ""}` +
    (r.total > r.items.length ? T` (${r.items.length} shown: type more to narrow)` : "");
  $("#cloud-st").innerHTML = (r.providers || []).map(providerStatus).join("") + `<div>${nb}</div>`;
  $("#cloud-res").innerHTML =
    r.items
      .map(
        i =>
          `<div class="cres"><div class="cres-body">` +
          `<span class="cres-name"><b>${esc(i.label)}</b><span class="tag">${esc(i.provider_label)}</span></span>` +
          `<code>${esc(i.id)}</code><span>` +
          `${i.ctx ? T`${Math.round(i.ctx / 1000)}k context · ` : ""}` +
          `${i.price_in != null && i.price_out != null ? T`${usd(i.price_in)} in / ${usd(i.price_out)} out per million tokens` : T("price not published")}` +
          `${i.live === false ? ` · <span class="warn">${T("not in the live list")}</span>` : i.live && !i.in_catalog ? T(" · found live") : ""}` +
          `</span></div>` +
          (i.default
            ? `<span class="cres-done">${T("Already listed")}</span>`
            : i.added
              ? `<button class="sec" data-crm="${esc(i.id)}" data-cp="${esc(i.provider)}">${T("Remove")}</button>`
              : `<button class="sec" data-cadd="${esc(i.id)}" data-cp="${esc(i.provider)}">${T("Add")}</button>`) +
          `</div>`
      )
      .join("") || `<p class="cres-empty">${T("No model found.")}</p>`;
  $$("#cloud-res [data-cadd],#cloud-res [data-crm]").forEach(
    b =>
      (b.onclick = async () => {
        b.disabled = true;
        try {
          await api(b.dataset.cadd ? "/api/cloud/add" : "/api/cloud/remove", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ provider: b.dataset.cp, id: b.dataset.cadd || b.dataset.crm }),
          });
          state.cat = await api("/api/catalog");
          renderModels();
          plan();
          validate();
          cloudSearch();
        } catch (e) {
          $("#cloud-st").textContent = e.message;
          b.disabled = false;
        }
      })
  );
}

// ---------- Summary card ----------
export function plan() {
  const ms = sel("m"),
    hs = sel("h"),
    ps = sel("p"),
    r = Math.max(1, +$("#reps").value || 1),
    n = ms.length * hs.length * ps.length * r;
  let tot = 0,
    unk = 0;
  for (const m of ms)
    for (const h of hs)
      for (const p of ps) {
        const e = expected(m, h, p);
        if (e == null) unk += r;
        else tot += e * r;
      }
  const totals = {
    m: state.cat.models.filter(m => m.installed !== false).length,
    h: state.cat.harnesses.filter(h => h.available !== false).length,
    p: state.cat.prompts.length,
  };
  [
    ["m", ms],
    ["h", hs],
    ["p", ps],
  ].forEach(([k, l]) => {
    const el = $("#n-" + k);
    el.innerHTML = T`<b>${l.length}</b> of ${totals[k]}`;
    el.classList.toggle("zero", !l.length);
  });
  syncAll($("#all-m"), localModelInputs());
  syncAll($("#all-p"), promptInputs());
  $$("#prompts input[name=pdept]").forEach(b => syncAll(b, deptInputs(b.value)));
  const pl = (x, w, ws) => `${x} ${x === 1 ? w : ws}`;
  $("#plan-n").textContent = n.toLocaleString("en-US");
  $("#plan-unit").textContent = n === 1 ? T("run") : T("runs");
  $("#plan-formula").textContent =
    `${pl(ms.length, T("model"), T("models"))} × ${pl(hs.length, T("harness"), T("harnesses"))} × ` +
    `${pl(ps.length, T("prompt"), T("prompts"))} × ${r}`;
  // AI judge: grades the answers one by one after the runs, so its time adds up.
  const jid = $("#judge") ? $("#judge").value : "",
    jmeans = (judgeCfg && jid && judgeCfg.durations[jid]) || {};
  let jtot = 0,
    jn = 0;
  if (jid && judgeCfg)
    for (const p of ps) {
      const mode = judgeCfg.prompts[p];
      if (!mode) continue; // prompt without judge criteria: not graded
      jn += ms.length * hs.length * r;
      jtot += ms.length * hs.length * r * (jmeans[mode] || Object.values(jmeans)[0] || 0);
    }
  const jknown = !jn || Object.keys(jmeans).length > 0;
  $("#plan-eta").textContent = !n
    ? T("Pick at least one model, one harness and one prompt.")
    : (unk === n
        ? T("Duration unknown: no past run on this PC for these choices.")
        : T`About ${fmtDuration(tot + jtot)} on this PC` + (unk ? T`, plus ${pl(unk, T("run"), T("runs"))} never timed` : "")) +
      (jn
        ? jknown
          ? T` (AI judge included: ${fmtDuration(jtot)} for ${jn} answer(s))`
          : T` + AI judge time (${jn} answer(s), never timed on this PC)`
        : "");
}

// ---------- GitHub notice (results not shared) ----------
export async function ghNotice() {
  let t;
  try {
    t = await api("/api/team");
  } catch {
    return;
  }
  const g = t.github,
    el = $("#new-gh");
  if (t.syncing && !g) {
    setTimeout(ghNotice, 2000);
    return;
  }
  if (!g || g.ok || g.kind === "disabled") {
    el.classList.add("hide");
    return;
  }
  el.classList.remove("hide");
  el.innerHTML = T`<span class="warn">⚠ Résultats non partagés : ${esc({ auth: T("pas connecté à GitHub"), rights: T("pas les droits sur le dépôt"), network: T("GitHub injoignable") }[g.kind] || T("envoi impossible"))}.</span> <a href="#" id="gh-go">Comment faire</a>`;
  $("#gh-go").onclick = e => {
    e.preventDefault();
    show("results");
  };
}

// ---------- Presets ----------
function renderPresets() {
  const ps = state.cat.presets || [];
  $("#presets").innerHTML =
    ps
      .map(
        p =>
          `<button class="preset" type="button" data-preset="${esc(p.id)}" aria-pressed="false" title="${esc(p.description || "")}">` +
          `${esc(p.label)}</button>`
      )
      .join("") || `<span class="nr-sub">${T("No preset.")}</span>`;
  $$("#presets [data-preset]").forEach(b => (b.onclick = () => applyPreset(ps.find(p => p.id === b.dataset.preset))));
}
function applyPreset(p) {
  const bench = state.cat.models.filter(m => !m.discovered && !m.cloud && m.installed !== false).map(m => m.id);
  const ms = p.models === "benchmark" ? bench : p.models === "first" ? bench.slice(0, 1) : p.models || [];
  const ps = p.prompts === "all" ? state.cat.prompts.map(x => x.id) : p.prompts || [];
  const set = (name, ids) =>
    $$(`input[name=${name}]`).forEach(x => {
      if (!x.disabled) x.checked = ids.includes(x.value);
    });
  set("m", ms);
  set("h", p.harnesses || []);
  set("p", ps);
  $("#reps").value = p.repetitions || 1;
  $("#ctx").value = p.num_ctx || "";
  if (!$("#name").value || $("#name").dataset.preset)
    (($("#name").value = I18N.TS(p.label)), ($("#name").dataset.preset = "1")); // TS: English name when the UI is in English
  $$("#presets [data-preset]").forEach(b =>
    b.setAttribute("aria-pressed", b.dataset.preset === p.id ? "true" : "false")
  );
  const off = (p.harnesses || []).filter(h => !state.cat.harnesses.find(x => x.id === h && x.available));
  $("#preset-desc").innerHTML =
    esc(p.description || "") +
    (off.length
      ? T` <span class="warn">Pas installé sur ce PC : ${off.map(esc).join(", ")} (onglet Harnais).</span>`
      : "");
  plan();
  validate();
}

// ---------- Validation (messages under the fields; "Launch" is blocked while a value is invalid) ----------
function validate(info) {
  const v = id => $(id).value.trim(),
    n = id => Number(v(id)),
    bad = [];
  const reps = v("#reps"),
    ctx = v("#ctx"),
    thr = v("#thr");
  if (!reps || !Number.isInteger(n("#reps")) || n("#reps") < 1 || n("#reps") > 50)
    bad.push(["#ctx-hint", T("Répétitions : un nombre entier entre 1 et 50.")]);
  if (ctx && (!Number.isInteger(n("#ctx")) || n("#ctx") < 512 || n("#ctx") > 1048576))
    bad.push([
      "#ctx-hint",
      T("Fenêtre de contexte : entre 512 et 1 048 576 tokens, ou vide pour la valeur par défaut."),
    ]);
  // Harnesses that need a large context window (min_ctx, config/harnesses.yaml): launch blocked below it.
  if (state.cat && !ctx) {
    const need = Math.max(
      0,
      ...state.cat.harnesses.filter(h => h.min_ctx && sel("h").includes(h.id)).map(h => h.min_ctx)
    );
    const low = state.cat.models.filter(m => m.num_ctx && sel("m").includes(m.id) && m.num_ctx < need);
    if (need && low.length) {
      $("#ctx").value = need;
      return validate(
        T`Fenêtre de contexte mise à ${need.toLocaleString(T("fr-FR"))} tokens automatiquement : un harnais coché en a besoin (modifiable).`
      );
    }
  }
  if (state.cat && (!v("#ctx") || Number.isInteger(n("#ctx")))) {
    const ctx = v("#ctx");
    const hs = state.cat.harnesses.filter(h => h.min_ctx && sel("h").includes(h.id)),
      ms = state.cat.models.filter(m => m.num_ctx && sel("m").includes(m.id));
    for (const h of hs) {
      const low = ms.filter(m => (ctx ? n("#ctx") : m.num_ctx) < h.min_ctx);
      if (low.length) {
        bad.push([
          "#ctx-hint",
          T`${h.label} a besoin d'au moins ${h.min_ctx.toLocaleString(T("fr-FR"))} tokens de contexte (ses instructions en prennent ~6 000) : ` +
            T`${ctx ? T("la fenêtre choisie est trop petite") : T("la fenêtre par défaut de ") + low.map(m => m.id).join(", ") + T(" est trop petite")}. Mettre ${h.min_ctx} ou plus dans « Fenêtre de contexte », ou décocher ${h.label}.`,
        ]);
        break;
      }
    }
  }
  if (thr && (!Number.isInteger(n("#thr")) || n("#thr") < 1 || n("#thr") > 256))
    bad.push(["#thr-hint", T("Threads CPU : entre 1 et 256, ou vide pour laisser Ollama choisir.")]);
  else if (thr && state.cat && n("#thr") > state.cat.defaults.cpu_count)
    bad.push(["#thr-hint", T`Threads CPU : cette machine n'a que ${state.cat.defaults.cpu_count} cœurs.`, true]);
  $("#ctx-hint").textContent =
    bad
      .filter(b => b[0] === "#ctx-hint")
      .map(b => b[1])
      .join(" ") || (typeof info === "string" ? info : "");
  $("#thr-hint").textContent = bad
    .filter(b => b[0] === "#thr-hint")
    .map(b => b[1])
    .join(" ");
  ["#ctx-hint", "#thr-hint"].forEach(id =>
    $(id).classList.toggle(
      "warn",
      bad.some(b => b[0] === id)
    )
  );
  $("#launch").disabled = bad.some(b => !b[2]) || !runCount(); // too many threads is only a warning
}

async function launch() {
  $("#newmsg").textContent = "";
  const b = $("#launch");
  b.disabled = true;
  try {
    if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
  } catch {}
  try {
    const r = await api("/api/campaigns", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("#name").value,
        models: sel("m"),
        harnesses: sel("h"),
        prompts: sel("p"),
        repetitions: +$("#reps").value || 1,
        num_ctx: +$("#ctx").value || null,
        num_thread: +$("#thr").value || null,
        judge: $("#judge").value || null,
      }),
    });
    state.openCamp = r.id;
    state.detailDismissed = false;
    show("campaigns");
    openDetail(r.id);
    toast(T`Campaign #${r.id} launched`, "live");
  } catch (e) {
    $("#newmsg").textContent = e.message;
  }
  validate();
}

// AI judge of the form (config/judge.yaml): the choice is remembered on this PC.
// /api/judge: judges, mode of each judged prompt, mean grading time (for the estimated duration).
let judgeCfg = null;
export async function loadJudgeChoice() {
  let cfg;
  try {
    cfg = judgeCfg = await api("/api/judge");
  } catch {
    return;
  }
  let saved;
  try {
    saved = localStorage.getItem("campaign-judge");
  } catch {}
  const ok = cfg.judges.filter(j => !j.unavailable).map(j => j.id);
  const pick =
    saved != null && (saved === "" || ok.includes(saved)) ? saved : ok.includes(cfg.default) ? cfg.default : "";
  $("#judge").innerHTML =
    `<option value="">${T("No AI judge")}</option>` +
    cfg.judges
      .map(
        j =>
          `<option value="${esc(j.id)}"${j.unavailable ? " disabled" : ""}${j.id === pick ? " selected" : ""}>` +
          `${esc(j.label)}${j.unavailable ? " — " + esc(I18N.TS(j.unavailable)) : ""}</option>`
      )
      .join("");
  $("#judge").onchange = e => {
    try {
      localStorage.setItem("campaign-judge", e.target.value);
    } catch {}
    plan();
  };
  if (state.cat && state.cat.prompts) plan(); // else initNewRun() draws the summary once the catalog is loaded
}

// Called once by init() (main.js) when the catalog is loaded.
export function initNewRun() {
  renderPresets();
  renderModels();
  modelsWarn();
  renderHarnesses();
  renderPrompts();
  // Any manual change: the preset no longer matches exactly, so it is shown as not selected anymore.
  $("#tab-new").addEventListener("change", e => {
    if (e.target.matches("input")) $$("#presets [data-preset]").forEach(b => b.setAttribute("aria-pressed", "false"));
  });
  document.body.addEventListener("change", () => {
    plan();
    validate();
  });
  $("#reps").oninput = plan;
  plan();
  // Chained prompt: it needs the answer to its previous prompt, so ticking it also ticks the previous one.
  $("#prompts").addEventListener("change", e => {
    if (e.target.name === "pdept") {
      deptInputs(e.target.value).forEach(x => (x.checked = e.target.checked));
      return; // plan() and validate() run on the same change event (listener on the body)
    }
    const p = e.target.checked && state.cat.prompts.find(x => x.id === e.target.value && x.depends_on);
    const box = p && promptInputs().find(x => x.value === p.depends_on);
    if (box && !box.checked) {
      box.checked = true;
      toast(
        T`Also selected "${(state.cat.prompts.find(x => x.id === p.depends_on) || {}).title}": the chained prompt uses its answer`
      );
    }
  });
  $("#p-all").onclick = () => {
    $$("input[name=p]").forEach(x => (x.checked = true));
    plan();
    validate();
  };
  $("#p-none").onclick = () => {
    $$("input[name=p]").forEach(x => (x.checked = false));
    plan();
    validate();
  };
  $("#launch").onclick = launch;
  $("#all-m").onchange = e => {
    localModelInputs().forEach(x => (x.checked = e.target.checked));
    plan();
    validate();
  };
  $("#all-p").onchange = e => {
    promptInputs().forEach(x => (x.checked = e.target.checked));
    plan();
    validate();
  };
  // Number of automatic checks of each prompt (from the benchmark description).
  api("/api/benchmark")
    .then(b =>
      (b.prompts || []).forEach(p => {
        const el = document.querySelector(`[data-checks="${CSS.escape(p.id)}"]`);
        const n = Array.isArray(p.checks) ? p.checks.length : 0;
        if (el) el.textContent = n || "–";
      })
    )
    .catch(() => {});
  $("#cloud-q").oninput = () => {
    clearTimeout(cloudT);
    cloudT = setTimeout(cloudSearch, 250);
  };
  $("#cloud-q").onfocus = () => {
    if (!$("#cloud-res").innerHTML) cloudSearch();
  };
  ["#reps", "#ctx", "#thr"].forEach(id => $(id).addEventListener("input", validate));
  validate();
  const defs = state.cat.models
    .filter(m => m.num_ctx)
    .map(m => `${m.id}: ${m.num_ctx}`)
    .join(" · ");
  $("#ctx").title = T`Empty = value of config/models.yaml (${defs || T("no Ollama model")})`;
  $("#thr").title = T`Empty = Ollama's choice (this PC: ${state.cat.defaults.cpu_count} cores)`;
}
