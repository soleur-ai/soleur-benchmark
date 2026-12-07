// Entry point of the interface, loaded by index.html as an ES module.
//  1. every module wires its buttons and fields (its init…() function), in a fixed order;
//  2. the catalog (models, harnesses, prompts) is loaded, then the router opens the page named in the address;
//  3. background loops: campaign progress every 2 s, live timers every second, Ollama / GitHub status dots.
import { state } from "./state.js";
import { $, api, initCore } from "./core.js";
import { initCampaigns, renderLive, tick } from "./pages/campaigns.js";
import { initCompareSimple } from "./pages/compare-simple.js";
import { initComments } from "./pages/comments.js";
import { initCompare } from "./pages/compare.js";
import { initLeaderboard } from "./pages/leaderboard.js";
import { initHarnessesPage } from "./pages/harnesses.js";
import { initHistory, initHistoryPage } from "./pages/history.js";
import { initModelsPage } from "./pages/models.js";
import { ghNotice, initNewRun, loadJudgeChoice } from "./pages/new-run.js";
import { initOverview } from "./pages/overview.js";
import { initRender } from "./render.js";
import { initTheme } from "./theme.js";
import { initCmdk } from "./ui/cmdk.js";
import { initRouter, startRouter } from "./ui/router.js";
import { startStatus } from "./ui/status.js";

// Language: English by default, FR / EN button in the sidebar (js/i18n/i18n.js is a classic script: global I18N).
function initLanguageButton() {
  $("#lang").textContent = I18N.lang === "en" ? "FR" : "EN";
  $("#lang").title = I18N.lang === "en" ? "Passer en français" : "Switch to English";
  $("#lang").onclick = () => I18N.setLang(I18N.lang === "en" ? "fr" : "en");
  I18N.watch();
}

async function loadSharedData() {
  state.cat = await api("/api/catalog");
  try {
    state.hist = await api("/api/durations");
  } catch {
    state.hist = [];
  }
}

initCore();
initRouter();
initCmdk();
initCampaigns();
initHistory();
initHistoryPage();
initCompare();
initLeaderboard();
initCompareSimple();
initComments();
initRender();
initOverview();
initModelsPage();
initHarnessesPage();
initTheme();
initLanguageButton();

loadSharedData()
  .then(() => {
    initNewRun();
    tick();
    setInterval(tick, 2000);
    setInterval(renderLive, 1000);
  })
  .finally(startRouter);
ghNotice();
loadJudgeChoice();
startStatus();
