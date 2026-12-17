// Usage tab: tokens burned and money spent on paid cloud APIs by the team, ranking per person and per model (/api/usage).
import { $, $$, api, esc, mname } from "../core.js";

let data = null,
  sortPeople = { k: "total_tokens", dir: -1 },
  sortModels = { k: "total_tokens", dir: -1 };

// 11 128 533 -> "11.1M", 45 210 -> "45.2k": big numbers readable at a glance (exact value in the title).
const tok = n =>
  n >= 1e6 ? (n / 1e6).toFixed(n >= 1e7 ? 1 : 2) + "M" : n >= 1e3 ? (n / 1e3).toFixed(n >= 1e4 ? 0 : 1) + "k" : String(n);
const exact = n => Number(n).toLocaleString("en-US");
const usd = v => (v > 0 ? "$" + v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: v < 1 ? 4 : 2 }) : "$0");
const eur = v => "€" + (v / (data.eur_to_usd || 1.15)).toLocaleString("en-US", { maximumFractionDigits: 2, minimumFractionDigits: 2 });
const pct = (a, b) => (b ? Math.round((100 * a) / b) : 0);

export async function loadUsage() {
  try {
    data = await api("/api/usage");
  } catch (e) {
    $("#us-kpis").innerHTML = `<p class="msg">${esc(e.message)}</p>`;
    return;
  }
  renderKpis();
  renderCharts();
  renderPeople();
  renderModels();
}

function kpi(k, v, s, title = "", best = false) {
  return (
    `<div class="kpi ${best ? "best" : ""}"><div class="k">${k}</div>` +
    `<div class="v"${title ? ` title="${esc(title)}"` : ""}>${v}</div><div class="s">${s}</div></div>`
  );
}

// Cost of the runs per provider plus the AI judge, side by side, so they add up to the headline:
// "Scaleway $8.10 · OpenRouter $3.90 · AI judge $0.40" (paid runs of an unknown provider under "Cloud").
function costSplit(t) {
  const by = new Map();
  for (const m of data.models) if (m.cost > 0) by.set(m.provider || "", (by.get(m.provider || "") || 0) + m.cost);
  const parts = [...by]
    .sort((a, b) => b[1] - a[1])
    .map(([p, v]) => `${esc(p || T("Cloud"))} ${esc(usd(v))}`);
  if (t.judge_cost > 0) parts.push(T`AI judge ${esc(usd(t.judge_cost))}`);
  return parts.join(" · ");
}

function renderKpis() {
  const t = data.total;
  if (!t.runs) {
    $("#us-kpis").innerHTML = "";
    return;
  }
  const byTok = data.people[0],
    byCost = [...data.people].sort((a, b) => b.total_cost - a.total_cost)[0];
  $("#us-kpis").innerHTML =
    kpi(
      T("Tokens burned"),
      esc(tok(t.total_tokens)),
      T`${esc(tok(t.tokens))} by the models · ${esc(tok(t.judge_tokens))} by the AI judge`,
      exact(t.total_tokens) + " tokens",
      true
    ) +
    kpi(
      T("Spent on cloud APIs"),
      esc(usd(t.total_cost)),
      [`≈ ${esc(eur(t.total_cost))}`, costSplit(t)].filter(Boolean).join(" · ")
    ) +
    kpi(
      T("Biggest burner"),
      esc(byTok.who),
      T`${esc(tok(byTok.total_tokens))} tokens · ${pct(byTok.total_tokens, t.total_tokens)} % of the team`
    ) +
    (byCost && byCost.total_cost > 0
      ? kpi(
          T("Most expensive"),
          esc(byCost.who),
          T`${esc(usd(byCost.total_cost))} · ${pct(byCost.total_cost, t.total_cost)} % of the bill`
        )
      : kpi(T("Most expensive"), "–", T("Nothing paid yet")));
  $("#us-meta").textContent =
    T`${exact(t.runs)} runs · ${t.campaigns} campaign(s) · ${t.people} person(s) · ${t.grades} AI judge grade(s).` +
    " " +
    T("Click a column title to sort.");
}

// Sortable table: cols = [key, header, numeric?]; a click on a header sorts by it (again = other direction).
function head(cols, s) {
  return (
    "<thead><tr>" +
    cols
      .map(
        ([k, h, n]) =>
          `<th class="${n ? "n " : ""}${k ? "sort" : ""}${s.k === k ? " on" + (s.dir > 0 ? " asc" : "") : ""}"` +
          `${k ? ` data-sort="${k}"` : ""}>${h}</th>`
      )
      .join("") +
    "</tr></thead>"
  );
}
const sorted = (rows, s) =>
  [...rows].sort((a, b) => {
    const x = a[s.k],
      y = b[s.k];
    return (typeof x === "string" ? x.localeCompare(y) : x - y) * s.dir;
  });
function bindSort(sel, s, redraw) {
  $$(`${sel} th[data-sort]`).forEach(
    th =>
      (th.onclick = () => {
        const k = th.dataset.sort;
        if (s.k === k) s.dir = -s.dir;
        else Object.assign(s, { k, dir: ["who", "model"].includes(k) ? 1 : -1 });
        redraw();
      })
  );
}
const empty = msg =>
  `<tbody><tr><td><div class="empty"><p>${msg}</p>` +
  `<button class="sec" type="button" data-go="new">${T("New campaign")}</button></div></td></tr></tbody>`;
// Share of the team total, as a small bar (a <meter>: no inline style needed).
const share = (v, total) =>
  `<span class="us-share"><meter min="0" max="100" value="${pct(v, total)}"></meter><span>${pct(v, total)} %</span></span>`;

function renderPeople() {
  const t = data.total;
  if (!data.people.length) {
    $("#us-people").innerHTML = empty(T("No run yet: launch a campaign or fetch the team results."));
    return;
  }
  const cols = [
    ["", "#", true],
    ["who", T("Person")],
    ["campaigns", T("Campaigns"), true],
    ["runs", T("Runs"), true],
    ["tokens", T("Models' tokens"), true],
    ["judge_tokens", T("AI judge tokens"), true],
    ["total_tokens", T("Total tokens")],
    ["total_cost", T("Cloud cost")],
  ];
  $("#us-people").innerHTML =
    head(cols, sortPeople) +
    "<tbody>" +
    sorted(data.people, sortPeople)
      .map(
        (p, i) =>
          `<tr><td class="n mut">${i + 1}</td>` +
          `<td><b class="c-strong">${esc(p.who)}</b>${p.me ? ` <span class="tag">${T("you")}</span>` : ""}` +
          `<span class="rng">${T`${p.pcs} PC(s)`}</span></td>` +
          `<td class="n">${p.campaigns}</td>` +
          `<td class="n">${exact(p.runs)}${p.errors ? `<span class="rng s-error">${T`${p.errors} failed`}</span>` : ""}</td>` +
          `<td class="n" title="${T`${exact(p.tokens_in)} in · ${exact(p.tokens_out)} out`}">${tok(p.tokens)}</td>` +
          `<td class="n" title="${T`${p.grades} grade(s)`}">${tok(p.judge_tokens)}</td>` +
          `<td title="${exact(p.total_tokens)}"><b>${tok(p.total_tokens)}</b>${share(p.total_tokens, t.total_tokens)}</td>` +
          `<td title="${T`models ${usd(p.cost)} · AI judge ${usd(p.judge_cost)}`}"><b>${usd(p.total_cost)}</b>` +
          `<span class="rng">≈ ${eur(p.total_cost)}</span>${share(p.total_cost, t.total_cost)}</td></tr>`
      )
      .join("") +
    "</tbody>";
  bindSort("#us-people", sortPeople, renderPeople);
}

function renderModels() {
  if (!data.models.length) {
    $("#us-models").innerHTML = "";
    return;
  }
  const cols = [
    ["model", T("Model")],
    ["people", T("People"), true],
    ["runs", T("Runs"), true],
    ["tokens", T("Tokens"), true],
    ["cost", T("Cost of the runs"), true],
    ["judge_cost", T("AI judge on its answers"), true],
  ];
  $("#us-models").innerHTML =
    head(cols, sortModels) +
    "<tbody>" +
    sorted(data.models, sortModels)
      .map(
        m =>
          `<tr><td><b class="c-strong">${esc(mname(m.model))}</b> ` +
          (m.paid
            ? `<span class="tag">${esc(m.provider || T("Cloud"))}</span>`
            : m.cloud
              ? `<span class="tag w">${T`${esc(m.provider || T("Cloud"))}, price unknown`}</span>`
              : `<span class="tag">${T("local, free")}</span>`) +
          `</td>` +
          `<td class="n">${m.people}</td><td class="n">${exact(m.runs)}</td>` +
          `<td class="n" title="${T`${exact(m.tokens_in)} in · ${exact(m.tokens_out)} out`}">${tok(m.tokens)}</td>` +
          `<td class="n">${m.paid ? usd(m.cost) : `<span class="mut">${m.cloud ? "?" : "$0"}</span>`}</td>` +
          `<td class="n" title="${T`${exact(m.judge_tokens)} tokens · ${m.grades} grade(s)`}">` +
          `${m.judge_cost > 0 ? usd(m.judge_cost) : '<span class="mut">–</span>'}</td></tr>`
      )
      .join("") +
    "</tbody>";
  bindSort("#us-models", sortModels, renderModels);
}

// ---------- Charts (inline SVG, no library) ----------
// Each person keeps one colour in every chart: slot from their rank by tokens (fixed order, never cycled); past the
// 5th, people fold into "Other" (neutral grey). Colours come from css/tokens.css (--series-*), validated for colour
// blindness; values are always written in the legend too, so colour never carries the meaning alone.
const SLOTS = 5;
function personColors() {
  const map = {};
  data.people.forEach((p, i) => (map[p.who] = i < SLOTS ? `var(--series-${i + 1})` : "var(--series-other)"));
  return map;
}
// Slices of one measure per person: the first 5 by tokens, then "Other"; empty slices are left out.
function personSlices(field, fmt) {
  const col = personColors(),
    out = [],
    other = { label: T("Other"), value: 0, color: "var(--series-other)", names: [] };
  data.people.forEach((p, i) => {
    if (i < SLOTS) out.push({ label: p.who, value: p[field], color: col[p.who], me: p.me });
    else {
      other.value += p[field];
      other.names.push(p.who);
    }
  });
  if (other.value > 0) out.push(other);
  return out.filter(x => x.value > 0).map(x => ({ ...x, text: fmt(x.value) }));
}
const R = 72,
  r = 48,
  C = 80;
function arc(a0, a1) {
  // Ring segment between angles a0 and a1 (radians, 0 = top, clockwise).
  const pt = (a, rad) => [C + rad * Math.sin(a), C - rad * Math.cos(a)].map(v => v.toFixed(2)).join(" ");
  const big = a1 - a0 > Math.PI ? 1 : 0;
  return `M${pt(a0, R)}A${R} ${R} 0 ${big} 1 ${pt(a1, R)}L${pt(a1, r)}A${r} ${r} 0 ${big} 0 ${pt(a0, r)}Z`;
}
function donut(id, title, sub, slices, center, centerSub) {
  const total = slices.reduce((t, x) => t + x.value, 0);
  if (!total) return "";
  let a = 0;
  const paths = slices
    .map((x, i) => {
      const span = (2 * Math.PI * x.value) / total,
        a1 = Math.min(a + span, a + 2 * Math.PI - 1e-4);
      const d =
        span >= 2 * Math.PI - 1e-3 ? arc(0, Math.PI) + arc(Math.PI, 2 * Math.PI - 1e-4) : arc(a, a1);
      a += span;
      return `<path d="${d}" fill="${x.color}" data-i="${i}"></path>`;
    })
    .join("");
  return (
    `<div class="panel us-chart" id="${id}"><div class="panel-head"><div><h2>${title}</h2>` +
    `<p class="panel-sub">${sub}</p></div></div>` +
    `<div class="us-donut"><svg viewBox="0 0 160 160" role="img" aria-label="${esc(title)}">${paths}` +
    `<text x="80" y="78" class="us-c1">${esc(center)}</text><text x="80" y="96" class="us-c2">${esc(centerSub)}</text></svg>` +
    `<ul class="us-legend">` +
    slices
      .map(
        (x, i) =>
          `<li data-i="${i}"><i class="us-sw" data-c="${i}"></i><span class="us-ln">${esc(x.label)}` +
          `${x.me ? ` <span class="tag">${T("you")}</span>` : ""}</span>` +
          `<span class="us-lv">${esc(x.text)}</span><span class="us-lp">${pct(x.value, total)} %</span></li>`
      )
      .join("") +
    `</ul></div></div>`
  );
}
function renderCharts() {
  const t = data.total,
    box = $("#us-charts");
  if (!t.runs) {
    box.innerHTML = "";
    $("#us-bars-panel").classList.add("hide");
    return;
  }
  const charts = [
    {
      id: "us-d-tok",
      title: T("Tokens by person"),
      sub: T("Models and AI judge together."),
      slices: personSlices("total_tokens", v => tok(v)),
      center: tok(t.total_tokens),
      centerSub: T("tokens"),
    },
    {
      id: "us-d-cost",
      title: T("Cloud cost by person"),
      sub: T("Estimated from the providers' prices."),
      slices: personSlices("total_cost", v => usd(v)),
      center: usd(t.total_cost),
      centerSub: eur(t.total_cost),
    },
    {
      id: "us-d-split",
      title: T("Where the tokens go"),
      sub: T("Models answering the prompts, or the AI judge grading them."),
      slices: [
        { label: T("AI judge"), value: t.judge_tokens, color: "var(--accent)", text: tok(t.judge_tokens) },
        { label: T("Models"), value: t.tokens, color: "var(--series-other)", text: tok(t.tokens) },
      ].filter(x => x.value > 0),
      center: pct(t.judge_tokens, t.total_tokens) + " %",
      centerSub: T("AI judge"),
    },
  ];
  box.innerHTML = charts.map(c => donut(c.id, c.title, c.sub, c.slices, c.center, c.centerSub)).join("");
  // Legend swatches take the slice colour (set from JS: no inline style in the markup).
  charts.forEach(c => {
    const el = $("#" + c.id);
    if (!el) return;
    $$(`#${c.id} .us-sw`).forEach(sw => (sw.style.background = c.slices[+sw.dataset.c].color));
    hoverDonut(el, c.slices);
  });
  renderBars();
}
// Hover a slice or its legend row: the others fade, a tooltip gives name, value and share.
function hoverDonut(el, slices) {
  const total = slices.reduce((t, x) => t + x.value, 0);
  const set = (i, e) => {
    el.classList.toggle("us-focus", i != null);
    [...el.querySelectorAll("[data-i]")].forEach(n => n.classList.toggle("on", +n.dataset.i === i));
    if (i == null) return tip(null);
    const x = slices[i];
    tip(e, x.label, `${x.text} · ${pct(x.value, total)} %` + (x.names && x.names.length ? ` · ${x.names.join(", ")}` : ""));
  };
  [...el.querySelectorAll("[data-i]")].forEach(n => {
    n.addEventListener("mousemove", e => set(+n.dataset.i, e));
    n.addEventListener("mouseleave", () => set(null));
  });
}
let tipEl = null;
function tip(e, title, line) {
  if (!tipEl) {
    tipEl = document.createElement("div");
    tipEl.className = "us-tip";
    tipEl.setAttribute("role", "tooltip");
    document.body.appendChild(tipEl);
  }
  if (!e) {
    tipEl.classList.remove("on");
    return;
  }
  tipEl.innerHTML = `<b>${esc(title)}</b><span>${esc(line)}</span>`;
  tipEl.classList.add("on");
  const w = tipEl.offsetWidth;
  tipEl.style.left = Math.min(e.clientX + 14, innerWidth - w - 8) + "px";
  tipEl.style.top = e.clientY + 14 + "px";
}
// Horizontal bars: cloud cost of each paid model (runs + AI judge on its answers), biggest first, top 8.
function renderBars() {
  const rows = data.models
    .filter(m => m.total_cost > 0)
    .sort((a, b) => b.total_cost - a.total_cost)
    .slice(0, 8);
  $("#us-bars-panel").classList.toggle("hide", !rows.length);
  if (!rows.length) return;
  const max = rows[0].total_cost;
  $("#us-bars").innerHTML = rows
    .map(
      (m, i) =>
        `<div class="us-bar" data-b="${i}"><span class="us-bl" title="${esc(m.model)}">${esc(mname(m.model))}</span>` +
        `<span class="us-bt"><i data-w="${((100 * m.total_cost) / max).toFixed(2)}"></i></span>` +
        `<span class="us-bv">${esc(usd(m.total_cost))}</span></div>`
    )
    .join("");
  $$("#us-bars i[data-w]").forEach(b => (b.style.width = b.dataset.w + "%"));
  $$("#us-bars .us-bar").forEach(row => {
    const m = rows[+row.dataset.b];
    row.addEventListener("mousemove", e =>
      tip(e, mname(m.model), T`runs ${usd(m.cost)} · AI judge ${usd(m.judge_cost)} · ${exact(m.total_tokens)} tokens`)
    );
    row.addEventListener("mouseleave", () => tip(null));
  });
}
