// Page addresses: #/new-run, #/campaigns, #/compare… Reloading keeps the open page and the browser Back button works.
import { state } from "../state.js";
import { $, $$, note } from "../core.js";
import { loadBench } from "../pages/bench.js";
import { loadCampaigns, openDetail } from "../pages/campaigns.js";
import { cTab, showCompareTab } from "../pages/compare-simple.js";
import { loadComments } from "../pages/comments.js";
import { loadHarnesses } from "../pages/harnesses.js";
import { loadResults } from "../pages/history.js";
import { loadModels } from "../pages/models.js";
import { loadOverview } from "../pages/overview.js";
import { loadUsage } from "../pages/usage.js";

const ROUTES = {
  overview: "overview",
  "new-run": "new",
  campaigns: "campaigns",
  compare: "compare",
  comments: "comments",
  history: "results",
  models: "models",
  harnesses: "harnesses",
  benchmark: "bench",
  usage: "usage",
};
const ROUTE_OF = Object.fromEntries(Object.entries(ROUTES).map(([slug, tab]) => [tab, slug]));
const tabFromHash = () => ROUTES[(location.hash.match(/^#\/([\w-]+)/) || [])[1]] || null;
export const navLabel = t => {
  if (t === "new") return T("New campaign"); // no sidebar button any more
  const b = document.querySelector(`.side-nav button[data-tab="${t}"] span`);
  return b ? b.textContent.trim() : "";
};

// Shown each time the New campaign page opens: a harness is an agent that runs on this PC with the user's rights
// (app/runner.py run_cli starts it in a temporary folder, but nothing confines it there).
function harnessWarning() {
  if ($("#ask").open) return;
  note(
    T("Warning: harnesses can access your files"),
    T(
      "A harness (OpenCode, Codex, Vibe…) runs on this computer with your user account. It starts in a temporary folder, but nothing stops the model from reading, changing or deleting your other files, whether it runs locally or in the cloud. A model alone (\"direct\", no harness) has no access to your files. Online models also send the prompts, and any file a harness reads, to their provider: Scaleway in Paris, or OpenRouter, which forwards each request to a model provider it chooses, often outside the EU. Only run harnesses on a computer where that is acceptable."
    )
  );
}

// Shows one tab and loads its data. Called by show() below, which also updates the address.
export function showTab(t) {
  $$("nav button").forEach(b => b.classList.toggle("on", b.dataset.tab === t));
  ["overview", "new", "campaigns", "results", "compare", "comments", "bench", "models", "harnesses", "usage"].forEach(x =>
    $("#tab-" + x).classList.toggle("hide", x !== t)
  );
  state.curTab = t;
  if (t === "overview") {
    loadOverview();
  }
  if (t === "new") {
    harnessWarning();
  }
  if (t === "campaigns") {
    loadCampaigns().then(() => {
      if (state.openCamp) openDetail(state.openCamp, true);
    });
  }
  if (t === "results") {
    loadResults();
  }
  if (t === "compare") {
    showCompareTab(cTab);
  }
  if (t === "comments") {
    loadComments();
  }
  if (t === "bench") {
    loadBench();
  }
  if (t === "models") {
    loadModels();
  }
  if (t === "harnesses") {
    loadHarnesses();
  }
  if (t === "usage") {
    loadUsage();
  }
}

// Opens a tab: showTab() of core.js switches the visible section and loads its data, then the address, the title
// and the breadcrumb follow.
export function show(t) {
  showTab(t);
  document.getElementById("crumb").textContent = navLabel(t);
  document.title = navLabel(t) + " · Soleur Bench";
  const h = "#/" + (ROUTE_OF[t] || t);
  if (location.hash !== h) history.pushState(null, "", h);
  setNavOpen(false);
}

// Called once by main.js when everything is loaded: opens the page named in the address.
export function startRouter() {
  const t = tabFromHash() || "overview";
  if (!location.hash) history.replaceState(null, "", "#/" + ROUTE_OF[t]);
  show(t);
}

// Small screens: the menu button opens the sidebar, the dark backdrop closes it.
function setNavOpen(open) {
  document.getElementById("app").classList.toggle("nav-open", open);
  document.getElementById("menu-btn").setAttribute("aria-expanded", open ? "true" : "false");
}

// Runs once, from main.js, when every module is loaded: event bindings of this file.
export function initRouter() {
  document.querySelectorAll("nav button").forEach(b => (b.onclick = () => show(b.dataset.tab)));
  window.addEventListener("popstate", () => {
    const t = tabFromHash();
    if (t && t !== state.curTab) show(t);
  });
  document.getElementById("menu-btn").onclick = () =>
    setNavOpen(!document.getElementById("app").classList.contains("nav-open"));
  document.getElementById("side-backdrop").onclick = () => setNavOpen(false);
  document.querySelector(".brand").addEventListener("click", e => {
    e.preventDefault();
    show("overview");
  });
}
