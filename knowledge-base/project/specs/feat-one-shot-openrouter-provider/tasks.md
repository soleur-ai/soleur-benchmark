# Tasks — feat-one-shot-openrouter-provider

Plan: `knowledge-base/project/plans/2026-12-17-feat-openrouter-cloud-provider-plan.md`
Lane: cross-domain (spec lacks a valid `lane:`, defaulted fail-closed).

## Phase 1 — Setup

- [x] 1.1 `git pull`, confirm branch `feat-one-shot-openrouter-provider`, run `./test.sh` once to record the green baseline.
- [x] 1.2 Export `AUTO_SHARE=0` for every manual run (results pushed to `resultats` are public).
- [x] 1.3 Read `docs/DESIGN.md` §0 before touching any UI file.
- [x] 1.4 Fetch `GET https://openrouter.ai/api/v1/models` (no key) and pick the curated OpenRouter entries with the
      plan's script-checked rule (chat endpoint, text output, priced, not excluded, `_ID` regex, `seed`/`max_tokens`/
      `temperature` in `supported_parameters`, open-weight, not a Scaleway duplicate); keep the script output dated.

## Phase 2 — Core

### 2.1 Backend (generic capabilities)

- [x] 2.1.1 `app/cloud.py`: `_price`, `known_prices`, `to_model` (`images`, `max_output`, `extra_body`, `max_tokens` cap),
        `provider_labels`, duplicate-id drop + warning in `providers()`, required `CloudIn.provider`.
- [x] 2.1.2 `app/cloud.py`: `live_models` (public flag, metadata parse, `exclude`), search items with provider label and
        `$` prices, status per provider, add-time snapshot from the server cache, 503 when the list is unreachable.
- [x] 2.1.3 `app/runner.py`: `extra_body` merge, per-call cost (with price fallback) and mid-stream error in
        `run_direct`; `upstream_error` (401/402 fixed texts, no body); `harness_model_id` alias in `run_cli`;
        collector fields (`cost`, `alias`, per-chat-call sequence and outcome) read by `run_cli`; `child_env()` strips
        every provider/judge key from the harness environment; `harness_mapping()` extracted; JSON `error.message`
        in direct HTTP errors.
- [x] 2.1.4 `app/proxy.py`: path allowlist (`POST chat/completions`, `POST responses`, `GET models[/<id>]`, else 404);
        `strip_body` then `extra_body` merge; per-call cost; chat-only outcome recording before yield (Chat and
        Responses failure shapes incl. `response.status == "failed"`, `response.incomplete` = ok); 401/402 fixed
        bodies and all other error bodies rebuilt from `code` + `message` (streaming, non-streaming, mid-stream
        chunks); alias in proxied `GET models`; no `follow_redirects`.
- [x] 2.1.5 `app/campaigns.py`: `run_cost` at lines 305 and 322; English model-not-found message.
- [x] 2.1.5b `app/share.py` `scrub_secrets` used in `app/api/team.py` `_share_payload` and before `runs.error` /
        `runs.response` are written in `app/campaigns.py`.
- [x] 2.1.6 `app/judge.py`: mid-stream error in `call_api`.
- [x] 2.1.7 `app/api/usage.py` (provider per model, catalog through `providers()`, `eur_to_usd` kept),
        `app/api/leaderboard.py:135` (`local` rule, `provider`), `app/api/catalog.py` (`price_in`/`price_out`,
        `hidden_cloud`, snapshot labels in `model_labels()`).

### 2.2 Configuration

- [x] 2.2.1 `config/cloud-catalog.yaml`: OpenRouter block (Scaleway stays first, `extra_body`, `strip_body`) + curated
        models from task 1.4.
- [x] 2.2.2 `.env.example`: `OPENROUTER_API_KEY=` and `OPENROUTER_BASE_URL=` (English comments, never-commit warning).
- [x] 2.2.3 `app/main.py` comment.

### 2.3 UI and translations

- [x] 2.3.1 New campaign: `new-run.html`, `new-run.js`, `css/pages/new-run.css` (group label, intro, empty note,
        row prices, `hidden_cloud` line, per-provider search status, provider tag, wrapping rules).
- [x] 2.3.2 Usage: `usage.html`, `usage.js`, `css/pages/usage.css` (title, € KPI kept, per-provider sub-line computed
        from `models[]`, tags, chart titles, costs note, and the four other Scaleway strings: `usage.html:6`, `:36`,
        `usage.js:127`, `:269`).
- [x] 2.3.3 `leaderboard.js` provider label; `ui/router.js` CLO warning sentence.
- [x] 2.3.4 `i18n-fr.js`: French for every new English string (`js`, `html`, `text` with `{0}` placeholders); remove
        stale `fr` keys whose English text is gone; KEEP the old French `srv` key in `i18n-en.js` (stored runs carry it).

### 2.4 Docs

- [x] 2.4.1 `README.md`: CLO paragraph on OpenRouter, own key/credits, excluded variants, Codex untested, Scaleway
        free-million remark moved here, residual risk (an agent running as the same OS user can read `.env`).
- [x] 2.4.2 `docs/DATA_SCIENCE.md` §5: cost source per call, mixed upstreams, backfill unchanged, leaderboard `local` rule.

## Phase 3 — Testing

- [x] 3.0 Before Phase 2.1 code changes: record the Scaleway direct bodies (`mistral-medium-3.5-128b`, `glm-5.3`) on
      `main` as literals for AC7 (characterization first).
- [x] 3.0b `tests/fake_agent.py` and the `tests/test_e2e.py` fake upstream gain the steps, routes and `case=` branches
      listed in the plan's Files to Edit.
- [x] 3.1 `tests/test_openrouter.py` (new, autouse socket guard, lazy app imports): AC1, AC3 (incl. `"n/a"`,
      `"1e400"`, `-x/y`), AC4, AC9f, `run_cost`, in-process proxy tests (outcome-shape table, error rebuilding, path
      allowlist, `strip_body`, AC9, AC10 proxy half); live-list parsing with one record per rejection rule (scenario 1), add
      snapshot, `extra_body` deep merge + `test_openrouter_entries_deny`, per-call cost, alias rendering over every
      harness (AC9b), `upstream_error`.
- [x] 3.2 Update `tests/test_cloud_models.py`: URL-routed fake, `test_search_catalog_without_key` rewritten (AC2),
      required `provider` (422), Guard 1 tests (`test_catalog_ids_unique`, `test_duplicate_id_dropped`,
      `test_usage_reads_catalog_through_providers`).
- [x] 3.3 `tests/test_run_direct.py` (AC5, AC7 recorded Scaleway body, AC8, AC9e, AC10), `tests/test_judge.py` (AC8).
- [x] 3.4 `run_cli`-level harness tests (AC6, AC9d ii-vii, AC9g) and three campaign-level cases in `tests/test_e2e.py`
      (AC9d i, AC5/AC6 cost storage, scenario 9 failure path); scenario 8b.
- [x] 3.5 `tests/test_usage.py` (AC11), `tests/test_leaderboard.py` (AC12 with VRAM/RAM None), both order-independent
      (monkeypatched `provider_labels` and Ollama ids, `DISCOVER_OLLAMA_MODELS=0`).
- [x] 3.5b AC9c: router.js sentence and its `i18n-fr.js` entry (grep check).
- [x] 3.6 Apply each Guard 1 mutation row to a scratch copy and confirm the named test fails (AC13).
- [x] 3.7 AC14 greps and AC16 greps return the expected output.
- [x] 3.8 `./test.sh` passes; when Docker is available, the test image also passes with `--network none` (AC15).
- [x] 3.9 AC17: `git diff --name-only origin/main...HEAD` lists only the planned files and pipeline artifacts.
- [ ] 3.10 CI's required `test` check passes on the pushed head.
