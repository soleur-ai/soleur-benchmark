// Shared helpers with no dependency on the pages: DOM shortcuts ($, $$), escaping (esc), API calls (api),
// number / size formatting, the confirm dialog (ask, note), segmented filters and drawer focus.
import { state } from "./state.js";

export const $ = s => document.querySelector(s),
  $$ = s => [...document.querySelectorAll(s)];
export const esc = s =>
  String(s ?? "").replace(
    /[&<>"']/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]
  );
export const api = async (u, o) => {
  const r = await fetch(u, o);
  if (!r.ok) {
    let d = "";
    try {
      d = (await r.json()).detail;
    } catch {}
    // 404/405 on an action of the interface: the server in memory is older than the page (git pull without restart).
    if ((r.status === 405 || (r.status === 404 && d === "Not Found")) && u.startsWith("/api/"))
      d = T`action inconnue du serveur : il tourne avec une ancienne version. Cliquer sur « Redémarrer maintenant » en haut, ou relancer ${state.launcher}`;
    throw new Error(d || r.status);
  }
  return r.json();
};
export const f = (v, d = 2) => (v == null ? "–" : Number(v).toFixed(d));
// Dollar amount (a cost, or a price per million tokens): "$0" for nothing, 2 decimals, up to 4 below $1 so cheap
// models stay readable ($0.0375). One formatter, so a price reads the same on every tab.
export const usd = v =>
  v > 0 ? "$" + v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: v < 1 ? 4 : 2 }) : "$0";
export const ST = {
  success: T("réussi"),
  error: T("erreur"),
  running: T("en cours"),
  pending: T("en attente"),
  cancelled: T("arrêtée"),
  done: T("terminée"),
};
// Reminder: OpenCode runs made before the 23/11 fix (wrong model, app folder visible). Kept, to be redone.
export const STALE_TIP = T(
  "Fait avant le correctif d'OpenCode du 23/11 : le harnais utilisait un autre modèle que celui choisi et pouvait lire les réponses attendues. Résultat gardé pour mémoire, à relancer."
);
export const staleBadge = n =>
  n ? T` <span class="stale" title="${STALE_TIP}">⚠ OpenCode à refaire${n > 1 ? T` (${n} essais)` : ""}</span>` : "";
// Readable name of a model (the ones installed from Hugging Face are called "hf.co/<repo>:<quantization>").
export const mname = id => {
  id = String(id ?? "");
  if (!id.startsWith("hf.co/")) return id;
  const m = state.cat && state.cat.models.find(x => x.id === id);
  if (m && m.label) return m.label; // catalog name ("EuroLLM 9B")
  const [repo, q] = id.split("/").pop().split(":");
  const base = repo.replace(/[-_.]?gguf$/i, "");
  return q ? `${base} (${q})` : base;
};
export const pill = s => `<span class="pill s-${esc(s)}">${esc(ST[s] || s)}</span>`;
export const nf = (v, d = 1) =>
  v == null ? "–" : Number(v).toLocaleString(T("fr-FR"), { maximumFractionDigits: d, minimumFractionDigits: d });
// Our own confirmation (instead of confirm()): "Cancel" has the focus by default, Esc = Cancel.
export function ask(title, text, yes = T("Confirmer"), danger = false) {
  const d = $("#ask"),
    y = $("#ask-yes");
  $("#ask-title").textContent = title;
  $("#ask-text").textContent = text || "";
  y.textContent = yes;
  y.className = danger ? "danger" : "pri";
  $("#ask-no").classList.toggle("hide", yes === "OK");
  return new Promise(res => {
    const done = v => {
      d.onclose = null;
      if (d.open) d.close();
      res(v);
    };
    y.onclick = () => done(true);
    $("#ask-no").onclick = () => done(false);
    d.onclose = () => res(false);
    d.showModal();
    (yes === "OK" ? y : $("#ask-no")).focus();
  });
}
export const note = (title, text) => ask(title, text, "OK");

// "7.5B" (billions of parameters) -> "7.5 billion".
export const params = s => {
  const m = String(s ?? "")
    .trim()
    .match(/^([\d.,]+)\s*([BM])$/i);
  if (!m) return s || "–";
  const n = Number(m[1].replace(",", "."));
  return nf(n, n % 1 ? 1 : 0) + (m[2].toUpperCase() === "B" ? T(" milliards") : T(" millions"));
};
// Short readable name of an automatic check (the server sends the key: "numbers_all"…).
const CHECK_NAME = {
  json_valid: T("JSON valide"),
  json_array: T("tableau JSON"),
  item_max_chars: T("longueur des éléments"),
  json_objects_keys: T("clés des objets"),
  keys_exact: T("clés exactes"),
  field_max_words: T("longueur d'un champ"),
  max_words: T("nombre de mots"),
  contains_all: T("mots obligatoires"),
  contains_any: T("mot attendu"),
  numbers_all: T("nombres attendus"),
  numbers_any: T("nombre attendu"),
  min_bullets: T("lignes à puces"),
  min_table_rows: T("lignes de tableau"),
  table_rows_info: T("lignes de tableau (info)"),
  bool_field: T("champ oui/non"),
  regex: T("formulation attendue"),
  sql_sqlite: T("script SQL"),
  landing_html: T("page HTML"),
  file_exists: T("fichier produit"),
};
export const cname = n => CHECK_NAME[n] || n;

export const sel = n => $$(`input[name=${n}]:checked`).map(x => x.value);
export const gb = b =>
  b == null
    ? "–"
    : (b / 1e9).toLocaleString(T("fr-FR"), { maximumFractionDigits: 1, minimumFractionDigits: 1 }) + T(" Go");
export const ROLE = { benchmark: T("Benchmark"), other: T("Autre"), derived: T("Dérivé (harnais)") };

// ---------- Catalog pages (Models, Harnesses) ----------
export const ORIG = { europe: T("Europe"), usa: T("USA"), chine: T("China") };
export const JSON_POST = body => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
// Pressed button of a segmented filter (All / Europe / USA / China)
export const segValue = id => ($(`#${id} [aria-pressed=true]`) || {}).dataset?.o || "";
export function segInit(id, onChange) {
  $$(`#${id} button`).forEach(
    b =>
      (b.onclick = () => {
        $$(`#${id} button`).forEach(x => x.setAttribute("aria-pressed", String(x === b)));
        onChange();
      })
  );
}
// Config texts (notes, reasons) stay in their own element: the translator matches them as whole texts.
export const cfgText = (s, cls) => (s ? `<span class="${cls || ""}">${esc(s)}</span>` : "");

// ---------- Drawers (Campaigns, History): keyboard focus goes into the drawer, then back to the row ----------
let drawerReturn = null;
export function drawerFocus(closeBtn) {
  drawerReturn = document.activeElement;
  // The drawer may only become visible once its data has loaded: try again for up to 2 s.
  let tries = 0;
  const focus = () => {
    const b = $(closeBtn);
    if (b && b.offsetParent !== null) b.focus({ preventScroll: true });
    else if (++tries < 40) setTimeout(focus, 50);
  };
  requestAnimationFrame(focus);
}
export function drawerRestore() {
  let el = drawerReturn;
  drawerReturn = null;
  // The list may have been drawn again meanwhile (Campaigns refreshes every 2 s): find the same row by its id.
  if (el && !el.isConnected) {
    const id = el.dataset?.id ?? el.dataset?.key;
    const attr = el.dataset?.id != null ? "data-id" : "data-key";
    el = id != null ? document.querySelector(`tr[${attr}="${CSS.escape(id)}"]`) : null;
  }
  if (el) el.focus({ preventScroll: true });
}

// Runs once, from main.js, when every module is loaded: event bindings of this file.
export function initCore() {
  // Clickable table rows: reachable with the keyboard (Tab), opened with Enter or Space.
  document.addEventListener("keydown", e => {
    const tr = e.target.closest && e.target.closest("tr.click");
    if (tr && e.target === tr && (e.key === "Enter" || e.key === " ")) {
      e.preventDefault();
      tr.click();
    }
  });
  new MutationObserver(() => $$("tr.click:not([tabindex])").forEach(tr => (tr.tabIndex = 0))).observe(document.body, {
    childList: true,
    subtree: true,
  });
}
