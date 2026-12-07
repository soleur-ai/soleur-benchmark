// Compare tab › Analysis › Hardware and Failures: every run (graded or not) of the current prompts, per
// model × harness × machine, with their filters. The leaderboard and the AI judge analyses are in leaderboard.js.
import { $, $$, STALE_TIP, api, esc, mname, nf } from "../core.js";
import { DEP } from "./criteria.js";

export const who = a => `${a.who}${a.machine ? " · " + a.machine : ""}`;
export const staleTag = a => (a.stale ? T` <span class="stale" title="${STALE_TIP}">⚠ à refaire</span>` : "");
// ---------- Filters ----------
const ALL = "*"; // filter "every machine"
export let sum = null;
const hlabel = h => (h === "direct" ? T("sans harnais") : h);
export const DSHORT = {
  engineering: T("Dév."),
  marketing: T("Marketing"),
  legal: T("Juridique"),
  finance: T("Finance"),
  operations: T("Opérations"),
  product: T("Produit"),
  sales: T("Ventes"),
  support: T("Support"),
};
export const allPcs = () => sum && sum.pc === ALL;
export const cfgName = r =>
  `${mname(r.model)} · ${hlabel(r.harness)}${allPcs() ? " · " + r.who : ""}${r.stale ? T(" · à refaire") : ""}`;
export const keepSel = (id, opts, first) => {
  const el = $(id),
    cur = el.value;
  el.innerHTML = (first || "") + opts.map(([v, l]) => `<option value="${esc(v)}">${esc(l)}</option>`).join("");
  if ([...el.options].some(o => o.value === cur)) el.value = cur;
};

export async function loadCompare() {
  const q = new URLSearchParams();
  if ($("#c-pc").value) q.set("pc", $("#c-pc").value); // empty on first opening: the server picks (this PC, else the machine with the most runs)
  if ($("#c-harn").value) q.set("harness", $("#c-harn").value);
  if ($("#c-dom").value) q.set("domain", $("#c-dom").value);
  if ($("#c-stale").checked) q.set("stale", "1");
  if ($("#c-orig").value) q.set("origin", $("#c-orig").value);
  let d;
  try {
    d = await api("/api/summary?" + q);
  } catch (e) {
    $("#m-table").innerHTML = `<tr><td class="msg">${esc(e.message)}</td></tr>`;
    return;
  }
  sum = d;
  keepSel("#c-pc", [
    ...d.pcs.map(p => [p.pc, T`${p.who}${p.machine ? " · " + p.machine : ""} (${p.runs} essais)`]),
    [ALL, T("Toutes les machines")],
  ]);
  $("#c-pc").value = d.pc;
  keepSel(
    "#c-harn",
    d.harnesses.map(h => [h, hlabel(h)]),
    T('<option value="">tous</option>')
  );
  keepSel(
    "#c-dom",
    d.domains.map(x => [x, DEP(x)]),
    T('<option value="">tous</option>')
  );
  keepSel(
    "#c-orig",
    d.origins.map(o => [o, ORIGIN[o] || o]),
    T('<option value="">toutes</option>')
  );
  $("#c-pcwarn").classList.toggle("hide", !(d.pc === ALL && d.pcs.length > 1));
  if (!$("#sub-hw").classList.contains("hide")) renderHardware();
  if (!$("#sub-fail").classList.contains("hide")) renderFailures();
}

const latCell = s =>
  s.n ? `${nf(s.median)} s${s.n > 1 ? `<span class="rng">${nf(s.min)} – ${nf(s.max)}</span>` : ""}` : "–";
// ---------- Gouvernance, nombres ----------
const ORIGIN = { europe: T("Europe"), usa: T("États-Unis"), chine: T("Chine") };
const metaTxt = m =>
  m && m.origin
    ? [m.maker, ORIGIN[m.origin] || m.origin, m.license].filter(Boolean).join(" · ")
    : T("origine inconnue (absent de config/catalog.yaml)");
const kfmt = v => (v == null ? "–" : v >= 1e6 ? nf(v / 1e6, 1) + " M" : v >= 1e4 ? nf(v / 1e3, 0) + " k" : nf(v, 0));
const mbGo = v => (v == null ? "–" : v >= 1024 ? nf(v / 1024, 1) + T(" Go") : nf(v, 0) + T(" Mo"));
// Generic sortable table: cols = [{k, l, v: r=>sort value, h: r=>html, cls}], sort state per table.
const tSort = {};
function sortable(el, cols, rows, def, onRow) {
  const st = (tSort[el] ??= { k: def.k, dir: def.dir });
  const c = cols.find(c => c.k === st.k) || cols[0];
  rows = [...rows].sort((a, b) => {
    const x = c.v ? c.v(a) : null,
      y = c.v ? c.v(b) : null;
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return (typeof x === "string" ? x.localeCompare(y) : x - y) * st.dir;
  });
  $(el).innerHTML =
    `<tr>` +
    `${cols.map(c => `<th class="${c.v ? "sort" : ""} ${c.cls || ""} ${st.k === c.k ? "on" + (st.dir > 0 ? " asc" : "") : ""}" ${c.v ? T`data-sk="${c.k}"` : ""}>${c.l}</th>`).join("")}` +
    `</tr>` +
    rows
      .map(
        (r, i) =>
          `<tr ${onRow ? T`class="click" tabindex="0" data-i="${i}"` : ""}>` +
          `${cols.map(c => `<td class="${c.cls || ""}">${c.h(r)}</td>`).join("")}</tr>`
      )
      .join("");
  $$(el + " th[data-sk]").forEach(
    h =>
      (h.onclick = () => {
        const k = h.dataset.sk;
        tSort[el] = st.k === k ? { k, dir: -st.dir } : { k, dir: def.asc?.includes(k) ? 1 : -1 };
        sortable(el, cols, rows, def, onRow);
      })
  );
  if (onRow)
    $$(el + " tr[data-i]").forEach(tr => {
      const go = () => onRow(rows[+tr.dataset.i]);
      tr.onclick = go;
      tr.onkeydown = e => {
        if (e.key === "Enter") go();
      };
    });
}
const cfgCell = r =>
  `<span class="cfg"><b>${esc(mname(r.model))}</b>` +
  `<span class="tag ${r.harness === "direct" ? "" : "h"}">${esc(hlabel(r.harness))}</span>` +
  `${staleTag(r)}</span>` +
  `<span class="rng">${esc(metaTxt(r.meta))}${allPcs() ? " · " + esc(who(r)) : ""}</span>`;
// ---------- Hardware and cost ----------
export function renderHardware() {
  const rows = sum.rows.filter(r => r.runs);
  const measured = rows.some(r => r.cpu_pct.n || r.gpu_util_pct.n);
  $("#m-meta").innerHTML =
    (measured
      ? ""
      : T(
          "<span class=\"warn\">Charge CPU / GPU pas encore mesurée sur ces essais : elle l'est pour les campagnes lancées avec cette version de l'app.</span> "
        )) +
    T(
      "Tokens utilisés = tokens lus + écrits, sur tous les essais réussis. Par réussite = total ÷ nombre d'essais conformes (le « coût par tâche réussie » du document Benchmark). "
    ) +
    T("Sans carte graphique : regarder la RAM du modèle et la charge CPU.");
  const spr = (s, f) => (s && s.n ? f(s.median) : "–");
  sortable(
    "#m-table",
    [
      { k: "name", l: T("Configuration"), v: r => cfgName(r).toLowerCase(), h: cfgCell },
      {
        k: "runs",
        l: T("Réussis"),
        cls: "n",
        v: r => r.runs,
        h: r => `<span class="${r.runs < 3 ? "few" : ""}">${r.runs}</span>`,
      },
      {
        k: "tot",
        l: T("Tokens utilisés"),
        cls: "n",
        v: r => r.tokens_total,
        h: r =>
          kfmt(r.tokens_total) +
          (r.tokens_estimated
            ? ' <span class="mut" title="Une partie estimée (~4 caractères par token)">~</span>'
            : ""),
      },
      {
        k: "per",
        l: T("Tokens / essai"),
        cls: "n",
        v: r => (r.tokens_in.median || 0) + (r.tokens_out.median || 0),
        h: r =>
          r.tokens_in.n
            ? T`${kfmt((r.tokens_in.median || 0) + (r.tokens_out.median || 0))}<span class="rng">${kfmt(r.tokens_in.median)} lus · ${kfmt(r.tokens_out.median)} écrits</span>`
            : "–",
      },
      {
        k: "succ",
        l: T("Tokens / réussite"),
        cls: "n",
        v: r => r.tokens_per_success,
        h: r =>
          r.tokens_per_success == null
            ? T('<span class="mut" title="Aucun essai conforme, ou pas de contrôle automatique">–</span>')
            : kfmt(r.tokens_per_success),
      },
      { k: "lat", l: T("Durée"), cls: "n", v: r => r.latency_s.median, h: r => latCell(r.latency_s) },
      { k: "tps", l: T("Tokens/s"), cls: "n", v: r => r.tokens_per_s.median, h: r => spr(r.tokens_per_s, v => nf(v)) },
      {
        k: "vram",
        l: T("VRAM du modèle"),
        cls: "n",
        v: r => r.vram_mb.median,
        h: r =>
          r.vram_mb.n
            ? `${mbGo(r.vram_mb.median)}${r.gpu_pct.n ? T`<span class="rng ${r.gpu_pct.median < 100 ? "warn" : ""}">${nf(r.gpu_pct.median, 0)} % sur le GPU</span>` : ""}`
            : "–",
      },
      { k: "ram", l: T("RAM du modèle"), cls: "n", v: r => r.ram_model_mb.median, h: r => spr(r.ram_model_mb, mbGo) },
      { k: "cpu", l: T("CPU moyen"), cls: "n", v: r => r.cpu_pct.median, h: r => spr(r.cpu_pct, v => nf(v, 0) + " %") },
      {
        k: "gpu",
        l: T("GPU moyen"),
        cls: "n",
        v: r => r.gpu_util_pct.median,
        h: r => spr(r.gpu_util_pct, v => nf(v, 0) + " %"),
      },
      {
        k: "peak",
        l: T("VRAM machine (pic)"),
        cls: "n",
        v: r => r.vram_peak_mb.max,
        h: r => (r.vram_peak_mb.n ? mbGo(r.vram_peak_mb.max) : "–"),
      },
    ],
    rows,
    { k: "succ", dir: 1, asc: ["name", "succ", "lat", "per", "tot", "vram", "ram", "cpu", "gpu", "peak"] }
  );
}

// ---------- Échecs ----------
let fCause = "";
export function renderFailures() {
  const rows = sum.rows,
    fl = sum.failures,
    tried = rows.reduce((a, r) => a + r.runs + r.failed, 0),
    nf_ = fl.length;
  const C = Object.fromEntries(sum.causes.map(c => [c.code, c])),
    by = {};
  for (const f of fl) by[f.cause] = (by[f.cause] || 0) + 1;
  const top = Object.entries(by).sort((a, b) => b[1] - a[1]);
  $("#f-cards").innerHTML =
    T`<div class="kpi"><div class="k">Taux d'échec</div><div class="v ${nf_ ? "s-error" : ""}">${tried ? nf((100 * nf_) / tried, 0) + " %" : "–"}</div><div class="s mut">${nf_} essai(s) en échec sur ${tried} tentés</div></div>` +
    T`<div class="kpi"><div class="k">Cause n° 1</div><div class="v fs16">${top.length ? esc(C[top[0][0]].label) : "–"}</div><div class="s mut">${top.length ? top[0][1] + T(" échec(s)") : T("aucun échec")}</div></div>` +
    T`<div class="kpi"><div class="k">Configurations touchées</div><div class="v">${rows.filter(r => r.failed).length}/${rows.length}</div><div class="s mut">modèle × harnais × machine</div></div>`;
  $("#f-causes").innerHTML = top.length
    ? top
        .map(
          ([c, n]) =>
            T`<button class="fc ${fCause === c ? "on" : ""}" data-fc="${c}"><span class="lbl"><b>${esc(C[c].label)}</b><span class="rng">Que faire : ${esc(C[c].todo)}</span></span>` +
            `<span class="track"><i style="width:${(100 * n) / top[0][1]}%"></i></span><span class="v">` +
            `${n} <span class="mut">(${nf((100 * n) / nf_, 0)} %)</span></span></button>`
        )
        .join("")
    : T('<p class="mut m0">Aucun échec avec ces filtres.</p>');
  $$("#f-causes [data-fc]").forEach(
    b =>
      (b.onclick = () => {
        fCause = fCause === b.dataset.fc ? "" : b.dataset.fc;
        renderFailures();
      })
  );
  sortable(
    "#f-table",
    [
      { k: "name", l: T("Configuration"), v: r => cfgName(r).toLowerCase(), h: cfgCell },
      { k: "tried", l: T("Tentés"), cls: "n", v: r => r.runs + r.failed, h: r => r.runs + r.failed },
      {
        k: "failed",
        l: T("Échecs"),
        cls: "n",
        v: r => r.failed,
        h: r => `<span class="${r.failed ? "s-error" : "mut"}">${r.failed}</span>`,
      },
      {
        k: "rate",
        l: T("Taux"),
        cls: "n",
        v: r => r.failed / (r.runs + r.failed || 1),
        h: r => (r.failed ? nf((100 * r.failed) / (r.runs + r.failed), 0) + " %" : "0 %"),
      },
      {
        k: "causes",
        l: T("Causes"),
        h: r =>
          Object.entries(r.causes)
            .map(([c, n]) => `<span class="tag w">${esc(C[c]?.label || c)} ×${n}</span>`)
            .join(" ") || '<span class="mut">–</span>',
      },
    ],
    rows.filter(r => r.failed || !fCause),
    { k: "failed", dir: -1, asc: ["name"] }
  );
  const list = fl.filter(f => !fCause || f.cause === fCause),
    titles = Object.fromEntries(sum.prompts.map(p => [p.id, p.title]));
  $("#f-list-t").textContent = fCause ? T`Détail des échecs : ${C[fCause].label}` : T("Détail des échecs");
  $("#f-list").innerHTML = list.length
    ? T`<tr><th>Configuration</th><th>Prompt</th><th class="n">Essai</th><th>Cause</th><th>Message</th></tr>` +
      list
        .map(
          f =>
            `<tr><td>${esc(mname(f.model))} <span class="tag ${f.harness === "direct" ? "" : "h"}">` +
            `${esc(hlabel(f.harness))}</span>` +
            `${allPcs() ? `<span class="rng">${esc(f.who)}</span>` : ""}</td>` +
            `<td class="ws-normal">${esc(titles[f.prompt_id] || f.prompt_id)}</td><td class="n">` +
            `${f.repetition ?? "–"}</td><td><span class="tag w">${esc(f.cause_label)}</span></td>` +
            `<td class="ck c-1">${esc(f.error)}</td></tr>`
        )
        .join("")
    : T('<tr><td class="mut">Aucun échec.</td></tr>');
}

// Runs once, from main.js, when every module is loaded: event bindings of this file.
export function initCompare() {
  ["c-dom", "c-pc", "c-harn", "c-stale", "c-orig"].forEach(id => ($("#" + id).onchange = () => loadCompare()));
}
