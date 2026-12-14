# Contributing to Soleur Bench

How to use the app is in the [README](README.md). This file is for people (and AI agents) who change the code.

## Workflow

1. `git pull` before you start and again before you push.
2. Work in a branch (`git switch -c feat/my-change`), never directly on `main`, and open a pull request.
3. Run the tests before pushing: `./test.sh` (Windows: `.\test.bat`). The CI runs them too.
4. Everything new is written in **English**: code, comments, commit messages, pull requests, docs and texts shown
   in the interface. Older French texts stay until someone touches them.

After a `git pull`, restart the app (`./start.sh stop` then `./start.sh`): Python code is only reloaded on restart.
HTML, CSS and JavaScript are read on every page load.

## Where things are

| Path | Role |
|---|---|
| `app/main.py` | Starts the FastAPI server and mounts the routers |
| `app/api/*.py` | `/api/...` routes, one module per area (campaigns, catalog, Ollama, team…) |
| `app/state.py` | Shared server state (database, running campaign…) |
| `app/page.py` | Builds the page: `index.html` (frame) + `pages/*.html` (one per tab) + `dialogs/*.html` |
| `app/static/css/` | `tokens.css` (**every color**, size, duration), `base.css`, `layout.css`, `components.css`, `pages/*.css` |
| `app/static/js/` | ES modules: `core.js` (helpers), `pages/*.js` (one per tab), `render.js`, `ui/`, `main.js` (entry), `i18n/` |
| `app/runner.py` | Runs one trial (model alone or through a harness) |
| `app/proxy.py` | Proxy between the harness and the model: counts tokens and latency |
| `app/campaigns.py`, `app/stats.py`, `app/checks.py` | Campaigns, statistics, automatic checks |
| `app/share.py` | Sharing of results on the `resultats` branch |
| `config/*.yaml` | Models, harnesses, catalogs, criteria, presets |
| `prompts/` | DoctoAnimo context + benchmark prompts (**editing a prompt changes its version**: its older answers are no longer compared; adding one changes nothing) |
| `data/` | Local SQLite database, logs, worktree of the `resultats` branch (never committed) |
| `docs/DESIGN.md` | The design system and its rules |
| `docs/DATA_SCIENCE.md` | Every calculation (gaps, tags, adjusted score…): method, limits, code. Add yours there |

## Rules

- **Never commit `.env`** (it holds paid API keys).
- **`main` = code, `resultats` = results**, pushed by the app. Never write to `resultats` by hand, never put code there.
- Results pushed to `resultats` are **public**. The PC name is anonymous by default (`pc-` + a hash of the host name;
  set `PC_NAME` to choose one) and your home folder is replaced by `~`. While testing, run with `AUTO_SHARE=0`
  so nothing is shared (the automated tests do).
- **Before touching the interface, read `docs/DESIGN.md`, section 0.** `tests/test_design_rules.py` checks part of it.
- Files in `app/static/js/` are **ES modules**: import what you use, export what others use; `main.js` is the only
  `<script>`. A value changed by several files lives in `js/state.js`. No `onclick="…"` in HTML. `grep` a name
  before adding a function: two files must not export the same name.
- The interface is in English by default (FR / EN toggle). French texts already in the code are translated in
  `app/static/js/i18n/i18n-en.js` (key = exact French text): `js` section for `T("…")` in JavaScript, `html` for
  fixed HTML, `srv` for Python messages and `config/*.yaml`. **Text written in English needs its French translation**
  in `app/static/js/i18n/i18n-fr.js` (key = exact English text), otherwise it stays in English in French mode: wrap
  it in `T("…")` / ``T`… ${x} …` `` in JavaScript and add it to the `js` section; `html` for fixed HTML; `text` for
  Python messages, config texts and any other text shown in the page (matched on the whole text).
  The benchmark content (`prompts/`) stays in English in both modes.
  Never pass through `T(...)` a value that is compared in code or sent to the server. `tests/test_i18n.py` checks the
  two files, and that every `T(...)` text has a translation.
- Model answers are **untrusted data**: always display them escaped (see "Sécurité" in the README).

## Known pitfalls

- **OpenCode** uses the `PWD` variable (not the process working directory) to find its project folder: `run_cli`
  must set `PWD`, otherwise the trial's config is ignored.
- Ollama's OpenAI API **ignores `num_ctx`**: the app creates derived models `<model>-ctx<N>`.
- Do not stop processes with `pkill -f <pattern>`: it can kill your own shell. Use the PID (`data/local.pid`,
  `data/ollama.pid`) or `./start.sh stop`.
- A harness run with no call through the proxy is refused: if it answered anyway, it used another model.
- The CI Docker image has no `git`: tests must not call git directly.

## Contributor License Agreement (CLA)

Before your first pull request can be merged, you must sign the [Individual Contributor License Agreement](https://soleur.ai/legal/individual-cla/) (v1.1). The CLA bot will prompt you automatically on your first PR.

- **How it works:** Comment `I have read the CLA Document and I hereby sign the CLA` on your first PR. You sign once for the entire `Soleur-ai` organization.
- **Employer / university ownership:** If your employer or academic institution has IP rights over your contributions, email <legal@jikigai.com> before signing so we can coordinate a [Corporate CLA](https://soleur.ai/legal/corporate-cla/) or written clearance.
- **Clean-title check:** Contribute original work (or properly declared compatible third-party code) on your own time/equipment (or with cleared authorization), with no confidential or proprietary code from any current or former employer or *alternance* host.
