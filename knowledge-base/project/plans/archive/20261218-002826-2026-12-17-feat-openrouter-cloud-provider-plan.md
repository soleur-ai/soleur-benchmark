---
title: "feat: OpenRouter as a second paid cloud provider next to Scaleway"
type: feat
date: 2026-12-17
slug: feat-openrouter-cloud-provider
branch: feat-one-shot-openrouter-provider
issue: none
lane: cross-domain
closes: none
priority: normal
domain: engineering
brand_survival_threshold: aggregate pattern
---

# feat: OpenRouter as a second paid cloud provider next to Scaleway

## Enhancement Summary

**Deepened on:** 2026-12-17
**Sections enhanced:** 9 (Property List, External documentation, Proposed Solution items 2-13, UI, Technical
Considerations, Files to Edit, Acceptance Criteria, Test Scenarios, Encryption Posture)
**Research agents used:** soleur:engineering:review:security-sentinel, soleur:engineering:review:test-design-reviewer,
soleur:engineering:research:framework-docs-researcher (OpenRouter docs, fetched 2026-12-17), a verify-the-negative /
post-edit self-audit sweep (general-purpose). No project learnings exist (`knowledge-base/project/learnings/` absent);
no installed skill matched the Python + vanilla-JS stack.

### Key Improvements
1. P3 was false on `main`: `run_cli` passes `**os.environ`, so provider keys (already `SCW_SECRET_KEY`) reach every
   harness. New item 11 (`runner.child_env()`), item 13 (secret scrub before storing and sharing) and AC9g.
2. Error bodies other than 401/402 also leak: OpenRouter's 403 moderation `metadata.flagged_input` echoes up to 100
   characters of the input. Every relayed error body is now rebuilt from `code` + `message` only (item 9).
3. The proxy is narrowed to the four paths harnesses use (item 12) and strips harness-controlled routing fields
   (`models`, `plugins`, …) via a catalog `strip_body:` list (item 5).
4. Tests: one-record-per-rule fixtures extended (`"n/a"`, `"1e400"`, `-x/y`), AC8 split into two fixtures, AC5/AC10
   boundary rows, order-independent AC11/AC12, AC9d made falsifiable with a positive control and fixture changes
   named in Files to Edit, most proxy-outcome checks moved in-process.

### New Considerations Discovered
- Responses API failure is documented as `response.status == "failed"`; `response.failed`/`error` events come from SDK
  examples only; `response.incomplete` carries usage and is counted as `ok` (item 7).
- A routing mismatch returns 503 ("no available model provider that meets your routing requirements") or 404 (account
  provider allowlist + `only`); both surface as ordinary failed runs with their message.
- `usage.cost` is documented in "credits"; the plan treats 1 credit = $1 (OpenRouter's pricing page convention) and
  DATA_SCIENCE.md §5 says so.
- Residual risk documented, not fixed: an agent running as the same OS user can read `.env` or `/proc/<pid>/environ`;
  proxy run keys are predictable (`r{rid}a{attempt}`, pre-existing). Both recorded as follow-ups in
  decision-challenges.md.

## Overview

> Spec lacks valid lane: — defaulted to cross-domain (TR2 fail-closed).

Soleur Bench can run paid online models through one provider today (Scaleway Generative APIs, OpenAI-compatible).
This plan adds OpenRouter (`https://openrouter.ai/api/v1`, OpenAI-compatible, key in `OPENROUTER_API_KEY`) as a
second provider with the same behaviour: models hidden without the key, a searchable catalog plus live list on the
New campaign page, the key added only by the app's proxy (harnesses get a fake key), costs counted in the Usage tab,
and English UI texts with French translations.

The provider list is already data-driven (`config/cloud-catalog.yaml` → `providers:`, iterated by `app/cloud.py`).
The work is therefore: one new catalog entry, a handful of small generic capabilities OpenRouter needs (USD prices,
public live list with prices, measured cost from `usage.cost`, extra request-body fields, safe harness model alias,
mid-stream error detection), and removing the places that still assume "cloud = Scaleway".

## Research Reconciliation — Spec vs. Codebase

| Brief claim | Reality (verified 2026-12-17) | Plan response |
|---|---|---|
| "Find how Scaleway is wired end-to-end … prefer a generalization that makes adding providers data-driven if the code is hard-coded to Scaleway" | The provider list is ALREADY data-driven (one hard-coded default remains: `class CloudIn: provider: str = "scaleway"`, `app/cloud.py:116`): `config/cloud-catalog.yaml:11-15` (`providers:` with `id`, `label`, `key_env`, `base_url`, `max_tokens`, `eur_to_usd`, `models`), iterated generically by `app/cloud.py:23-25,120-166`. Scaleway is hard-coded only in `app/api/usage.py:31-45,144`, `app/api/leaderboard.py:135` (indirectly: `":" in model` = local), UI texts (`new-run.html:34,44,52,56`, `new-run.js:143-145,192-212`, `usage.html:6,14,36,43`, `usage.js:1,13,53,127,172,268-269,329`) and docs. | No new adapter layer (CTO F1). Add one provider entry + de-hardcode the listed spots. |
| "Scaleway apparently through an OpenAI-compatible API" | Confirmed: `api: openai`, `base_url` per model, `run_direct` POSTs `{base_url}/chat/completions` (`app/runner.py:56-117`). | OpenRouter reuses the same path. |
| "harness configs (OpenCode provider config etc.)" | Harness configs never name a provider: every CLI harness talks to the app proxy `/proxy/{run}/v1` with a fake key (`app/runner.py:455-480`); the proxy injects the real key and forces `body.model` (`app/proxy.py:44-57`). | No per-provider harness config. One generic change: a slash-free model alias for harnesses (OpenRouter ids are `vendor/model`). |
| "proxy routing" | The proxy relays to `st["upstream"]["base_url"]` with `Authorization` (plus `Content-Type`) and no other provider header; it sums `usage.prompt_tokens/completion_tokens` and ignores `usage.cost` (`app/proxy.py:82-89`). | Proxy adds per-provider extra body fields and sums `usage.cost`. |
| "pricing/cost if any" | Cost = tokens × catalog price (`app/runner.py:51-53`), catalog prices are € per Mtok × `eur_to_usd` (`app/cloud.py:28-46`). `usage.py` keeps ONE global rate (the last provider's). | USD price fields + measured `usage.cost` first (CTO F2, F3); per-provider totals in the Usage tab. |
| (implicit) "the judge runs on Scaleway" | `config/judge.yaml` judges are Scaleway-only by a recorded residency rule ("hosted in Europe (Scaleway, Paris)"). | Judges stay on Scaleway (operator scope row). Only generic fixes touch `app/judge.py` (mid-stream error, extra body). |

## Research Insights

### Premise Validation

No issue, PR or ADR is cited by the brief: no external premises to validate. Repo capability claims made in this
plan were checked by grep/read (file:line references inline). `gh issue list --search openrouter` returned nothing;
`gh issue list --label code-review --state open` returned `[]`.

### Property List (what the ask needs, as observable outcomes)

- P1. With `OPENROUTER_API_KEY` in `.env`, OpenRouter models can be found, added and run in a campaign, alone (direct)
  and through every harness, exactly like Scaleway models.
- P2. Without the key, OpenRouter models are hidden from the campaign model list (but browsable in search).
- P3. The OpenRouter key never reaches a harness process's environment or config, a file the app writes, or the public
  `resultats` branch (residual: an agent running as the same OS user can still read `.env`; documented, see item 11).
- P4. The cost of an OpenRouter run is recorded in $ and is correct (OpenRouter's price varies by upstream).
- P5. The UI (New campaign, Usage tab, Leaderboard) names the right provider for every cloud model and never says
  "Scaleway" about an OpenRouter model; every new English text has a French translation.
- P6. A failure at OpenRouter (bad key, no credits, upstream error mid-stream) is a visible failed run, never a
  silently truncated "success".
- P7. Existing Scaleway behaviour and stored costs are unchanged; tests change only where AC2, AC4 and AC9e say.

### Cut List (mechanisms considered and removed before research)

- New provider-adapter module → P1 is already covered by the generic `providers:` loop in `app/cloud.py`. Cut (CTO F1).
- Renaming every price field to neutral names → P4 is covered by adding optional `in_usd`/`out_usd`. Cut (CTO F2).
- `provider` column in `runs` + shared-file schema → P5 is covered by an id → provider map derived from the catalog,
  `models.yaml` and `data/cloud-models.json`. Cut (CTO F8).
- Translating `reasoning_effort` into OpenRouter's `reasoning: {effort}` → top-level `reasoning_effort` is an
  accepted OpenRouter parameter (docs, parameters page, fetched 2026-12-17). Cut.
- OpenRouter attribution headers (`HTTP-Referer`, `X-OpenRouter-Title`) → serve no property (only public app
  rankings). Cut (CTO F6).
- `require_parameters: true` in the routing preferences → direct runs always send `seed`; with it many models become
  unroutable for direct runs only, breaking direct-vs-harness comparability. Cut at plan review (both review panels).
- `extra_body` merge in the AI-judge call → no judge uses it in this PR. Cut at plan review.
- Measured `usage.cost` in the AI-judge path → judges stay on Scaleway; a future OpenRouter judge still gets a cost
  from its `price_*` fields in `config/judge.yaml` (`app/judge.py:419`). Cut (narrowing of CTO F3, recorded).
- OpenRouter default models in `config/models.yaml` → defaults become every teammate's comparison set; P1 is served
  by catalog + search. Cut (CTO F9).

### Relevant files (read for this plan)

- `config/cloud-catalog.yaml` — provider list (Scaleway only), per-model `in_eur`/`out_eur`/`ctx`/`max_tokens`/`reasoning_effort`.
- `app/cloud.py` — `providers()`, `known_prices()` (€ only, line 35), `to_model()` (line 49), `added()`/`user_models()`
  (`data/cloud-models.json`), `live_ids()` (key required, ids only, 10-min cache), router `/api/cloud/search|add|remove`.
- `app/config.py:80-91` — `load_models()`: models.yaml + user-added, hidden when `requires_env` is unset/blank.
- `app/runner.py:51-53` `cost_usd`; `:56-117` `run_direct` (streams, reads `usage`, ignores chunk `error`);
  `:120-133` `empty_answer`; `:446-532` `run_cli` (mapping `{model}` = real id, fake key `OPENAI_API_KEY=x`).
- `app/proxy.py:44-162` — relay, `body["model"] = up["id"]`, output cap, `strip_images` when `images: false`, usage sums.
- `app/campaigns.py:293-322` — stores `cost_usd(model, …)` for success and failure.
- `app/judge.py:269-325` — `call_api` streamed judge call (same mid-stream-error gap).
- `app/api/usage.py:30-42,144,148` — single `eur_to_usd`, `cloud` flag; `app/static/js/pages/usage.js:13` converts all $ to €.
- `app/api/leaderboard.py:135` — `"local": ":" in model or …` (an OpenRouter `vendor/model:variant` id would read as local).
- `app/api/compare.py:41,144-150` — backfills cost from `known_prices()` only when stored cost is 0/empty.
- `app/api/catalog.py:34-50` — `model_labels()` already reads every provider's catalog labels.
- `app/static/pages/new-run.html:34-57`, `app/static/js/pages/new-run.js:50-60,125-146,192-255` — cloud group, search UI.
- `tests/test_cloud_models.py`, `tests/test_run_direct.py` (MockTransport pattern), `tests/test_judge.py:27-66`
  (uvicorn fake upstream), `tests/test_e2e.py:78-135` (fake chat server + harness via `fake_agent.py`), `tests/test_usage.py:46`.

### External documentation (OpenRouter, fetched 2026-12-17; Context7 quota was exhausted, official pages used)

- Usage accounting (<https://openrouter.ai/docs/use-cases/usage-accounting>): usage incl. `cost` (credits = $) and
  `completion_tokens_details.reasoning_tokens` is ALWAYS included; `usage: {include: true}` and
  `stream_options.include_usage` are deprecated, no effect (harmless to keep sending).
- Streaming (<https://openrouter.ai/docs/api-reference/streaming>): SSE comment lines `: OPENROUTER PROCESSING`;
  usage in a final chunk just before `[DONE]`; mid-stream errors after HTTP 200 arrive as a chunk with top-level
  `error` and `choices[].finish_reason: "error"`; pre-stream errors are JSON `{error: {code, message}}` with HTTP
  400/401/402/403/408/429/502/503.
- Parameters (<https://openrouter.ai/docs/api-reference/parameters>): `reasoning_effort`, `seed`, `max_tokens` accepted.
- Models (<https://openrouter.ai/docs/api-reference/list-available-models>): `GET /api/v1/models` auth OPTIONAL.
  Measured with `curl -s https://openrouter.ai/api/v1/models` (2026-12-17): 473 models; fields `id`, `name`,
  `context_length`, `pricing.prompt`/`pricing.completion` ($ per token, strings), `architecture.input_modalities` /
  `output_modalities`, `top_provider.max_completion_tokens`, `supported_parameters`, `endpoints` (list of API paths).
  Edge cases measured: router models (`openrouter/auto`, `nvidia/switchyard`, …) have pricing `"-1"`; `:batch`
  variants lack `/api/v1/chat/completions` in `endpoints`; `~vendor/…-latest` floating aliases fail the app's id
  regex `^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$` (`app/cloud.py:17`); 128 models declare `input_modalities` without `"image"` (recount 2026-12-17); longest id 56 chars.
- Attribution (<https://openrouter.ai/docs/app-attribution>): headers optional, only for public rankings.
- Provider routing (request body `provider: {…}`): `data_collection: "deny"`, `require_parameters: true`, `order`,
  `only`, `quantizations`, `allow_fallbacks`.

### OpenRouter docs verification (deepen pass, 2026-12-17)

Verified against https://openrouter.ai/docs (streaming, errors, usage-accounting, provider-routing, parameters,
responses overview): usage always included and sent in the final chunk before `[DONE]`; `include_usage` has no
effect; mid-stream error = top-level `error` (numeric `code` in Chat) + `finish_reason: "error"`; `/api/v1/models`
auth optional (473 models, 359 list `seed` in `supported_parameters`); router `-1` pricing (9 models); all 88 `:batch`
ids lack the chat endpoint; `provider` routing fields apply to Chat and Responses. Corrections folded in: 403 bodies
carry `error.metadata.flagged_input` (≤ 100 chars of input); Responses error `code` can be a string; Responses is not
labelled beta; Responses terminal failure is `response.status == "failed"`; `response.incomplete` carries usage; the
402 "tokens you can afford" wording is observed, not documented. Unverified: whether `supported_parameters` is a union
over upstream endpoints.

### Institutional learnings

`knowledge-base/project/learnings/` does not exist in this repository (only `knowledge-base/project/specs/` does);
the learnings-researcher was not run. CONTRIBUTING.md "Known pitfalls" applies: OpenCode needs `PWD` (unchanged),
Ollama ignores `num_ctx` (unchanged), "A harness run with no call through the proxy is refused" (unchanged), tests
must not call git, run with `AUTO_SHARE=0`.

### Functional overlap

`soleur:engineering:discovery:functional-discovery` found community OpenRouter skills (reference material only); none
adds a provider to this app. Nothing installed.

### CLAUDE.md / CONTRIBUTING conventions that bind this plan

New text in English; English UI text needs a French entry in `app/static/js/i18n/i18n-fr.js` (`js` for `T()`, `html`
for fixed HTML, `text` for server/config texts; key = exact English text); never pass `T()` output into compared
values or server payloads; `tests/test_i18n.py` + `tests/test_design_rules.py` gate this. Never commit `.env`.
Model answers are untrusted (escape with `esc()`); provider names, model ids and labels from the live list are
untrusted too (they come from OpenRouter) — always `esc()`. `docs/DATA_SCIENCE.md` documents every calculation.

## Stack Skills

None matched (`detect-nextjs-react.sh` → `stack=none`, `detect-mastra.sh` → `stack=none`, no `tsconfig.json`, no
`package.json`, no `Gemfile`). Python/FastAPI + vanilla ES modules.

## Problem Statement / Motivation

Scaleway's catalog is small (≈18 models, mostly open-weight). The team wants to benchmark models that are not on
Scaleway (other open-weight families, and frontier references) without one account per vendor. OpenRouter exposes
hundreds of models behind one OpenAI-compatible key, so it fits the app's existing "online model" path. Parity matters
because results are pooled and compared across the team: a model that runs differently (wrong cost, hidden errors,
mislabelled as local or as Scaleway) pollutes the shared leaderboard.

## Proposed Solution

[Updated 2026-12-17 after plan review: `require_parameters` dropped (one `extra_body` for both paths), proxy scrubs
401/402 bodies, `last_error` scoped to model calls with per-call sequence numbers, per-call cost fallback, `eur_to_usd`
and the € KPI kept, Guard 1 no longer raises at runtime, `max_out` renamed `max_output`, judge `extra_body` cut.]

### Catalog entry (`config/cloud-catalog.yaml`)

```yaml
  # OpenRouter (https://openrouter.ai): one key for many vendors. Prices in $ per million tokens (in_usd/out_usd),
  # read from GET /api/v1/models on <date>. The live list (public, no key needed) adds every other text model with
  # its price. Each request goes to an upstream provider chosen by OpenRouter, often outside the EU.
  - id: openrouter
    label: OpenRouter
    key_env: OPENROUTER_API_KEY
    base_url: ${OPENROUTER_BASE_URL:-https://openrouter.ai/api/v1}
    max_tokens: 16384
    public_models: true          # GET /models needs no key: browse + prices without a key, no Authorization sent
    # meta-routers, rate-limited free variants, batch-only ids, web-search variants (change the test conditions)
    exclude: ['^openrouter/', ':free$', ':batch$', ':online$']
    # Merged into the body of every model call (direct and through the proxy). `provider` here is OpenRouter's
    # routing-preferences object, NOT the app's provider label. deny = only upstreams whose stated policy is not to
    # store or train on prompts (a routing preference, not a guarantee).
    extra_body: {provider: {data_collection: deny}}
    # Removed from harness bodies before the merge: fallback models, routes, web search, presets change who answers.
    strip_body: [models, route, plugins, web_search_options, preset, transforms]
    models:
      - {id: <vendor/model>, label: "<Name> (<Vendor>)", ctx: <int>, in_usd: <float>, out_usd: <float>}
```

Scaleway stays the FIRST provider (`tests/test_cloud_models.py:114` reads `providers(...)[0]`). The curated
OpenRouter `models:` list (≈6-10 entries) is chosen at implementation time from the live list with this
script-checked rule: chat endpoint, text output, priced (no `-1`), not excluded, id passes the app regex,
`supported_parameters` contains `seed`, `max_tokens` and `temperature` (direct runs always send `seed`,
`app/campaigns.py:280`), NOT the same model as a Scaleway catalog entry; open-weight models only
(`is_open_weight: true` in the live record), families absent from Scaleway first — the benchmark's question is which
open, local or EU-hostable models handle the prompts, so closed frontier models stay reachable through search but are
not curated (CPO advisory). Prices and `ctx` are copied from the live list the same day and dated in the YAML comment
(no price is typed from memory).

### Generic capabilities (each is provider-agnostic; Scaleway entries simply do not use them)

1. **USD prices** — `app/cloud.py`: `_price(entry, provider) -> (in $/Mtok | None, out $/Mtok | None)`; `in_usd`
   wins, else `in_eur × eur_to_usd` (rate default 1.0, as `known_prices` today; Scaleway sets 1.15).
   `known_prices()` and `to_model()` use it. Search items return `price_in`/`price_out` in $.
2. **Public live list with metadata** — `live_ids()` becomes `live_models(p) -> (dict[id, meta] | None, err)`:
   - fetched when the key is set OR `public_models: true`; `Authorization` sent only when a key exists;
   - `meta` parsed defensively from OpenRouter-shaped fields when present: `pricing.prompt/completion` × 1e6 (must
     parse to a float ≥ 0, else the id is dropped); `context_length` int; `architecture.input_modalities` →
     `images: "image" in …`; `architecture.output_modalities` must contain `"text"` when present; `endpoints` must
     contain `/api/v1/chat/completions` when present; `top_provider.max_completion_tokens` int → `max_output`;
     `name` → label: C0/C1 control characters, `\x7f`, `\u2028`/`\u2029`, zero-width `\u200b-\u200f` and bidi
     `\u202a-\u202e`/`\u2066-\u2069` removed, whitespace collapsed, capped at 100 chars, id when empty. Every number
     (prices, `ctx`, `max_output`) must be a real number (not `bool`), `math.isfinite`, and in bounds (price ≤ 10,000
     $/Mtok; 1 ≤ `ctx`/`max_output` ≤ 10,000,000), else the field is dropped as malformed. Scaleway's `{id}`-only records give empty meta (unchanged behaviour);
   - `exclude` regexes applied after the existing `_ID` and `_NOT_CHAT` filters;
   - cache unchanged (10 min, per provider id). Status per provider `{provider, key, live, error, key_env}`.
3. **Snapshot at add time** — `CloudIn` loses its `provider = "scaleway"` default (`app/cloud.py:116`): both
   `provider` and `id` are required for `/api/cloud/add` AND `/api/cloud/remove` (a body without `provider` → 422;
   `tests/test_cloud_models.py:88-95` gains `provider`). `/api/cloud/add` keeps validating that the id is
   in the catalog or the live list; when the live list is unreachable and the id is not in the catalog it answers 503
   "<provider> list unreachable, try again" (not "unknown model"). For a live-only id it stores a snapshot copied from
   the SERVER-SIDE live cache: `{"provider", "id", "label", "ctx", "in_usd", "out_usd", "images", "max_output"}`, type
   checked on load (`added()` drops malformed fields, keeps the entry). `load_models()` stays network-free; an old
   entry without a snapshot still loads (price unknown, as today). `app/api/catalog.py:model_labels()` also reads the
   snapshot labels, so a live-only model keeps its name on the leaderboard and in comments.
4. **Model dict from catalog/snapshot** — `to_model()` passes through `images` (so `strip_images` protects text-only
   models in harness runs, `app/proxy.py:67-68`), `max_output` (the proxy already caps harness requests with
   `up.get("max_output") or up.get("max_tokens")`, `app/proxy.py:62`) and `extra_body` (an entry-level dict is DEEP-MERGED
   over the provider's at the `provider` key — escape hatch to pin an upstream with `provider.order/only` while keeping
   `data_collection: deny` unless the entry overrides that key explicitly; CTO ruling A); it sets `max_tokens =
   min(entry/provider max_tokens, max_output)` when `max_output` is known (avoids the HTTP 400 seen with Scaleway
   glm-5.3 when the requested output exceeds the model's limit).
5. **Extra body fields** — `run_direct` merges `model.get("extra_body")` into its body; the proxy merges
   `st["upstream"].get("extra_body")` into chat/responses bodies (`body.update(...)`, ours wins; the harness's own
   `provider` object is REPLACED, never merged). Before merging, the proxy removes the keys listed in the provider's
   `strip_body:` (OpenRouter: `models`, `route`, `plugins`, `web_search_options`, `preset`, `transforms`), so a harness
   cannot add fallback models, web search or presets that change which model answers or the test conditions. Scaleway and Ollama
   models have none: their bodies are unchanged.
6. **Measured cost, with per-call fallback** — for every model call that reports usage, its cost is `usage.cost` when
   it is a real number (not `bool`), finite and 0 ≤ cost ≤ 1,000 (a cost of `0` is a valid measured cost), otherwise tokens × the model's `price_*_per_mtok` (a call without `cost` — e.g. a Responses-API
   call — is never counted as $0):
   - `run_direct`: `extra["cost_usd"]` = that call's cost; `empty_answer` and the new stream-error exception carry
     `usage["cost"]`;
   - proxy `add_usage`: `st["cost"] += <call cost>` (needs `up["price_in_per_mtok"]`/`price_out_per_mtok`, already in
     the model dict); `run_cli` sets `extra["cost_usd"] = st["cost"]` when usage was seen, and `e.usage["cost"]` on
     failure;
   - `app/campaigns.py`: `run_cost(model, t_in, t_out, measured)` = `measured` when not None, else
     `cost_usd(model, t_in, t_out)`; used for success (line 322) and failure (accumulated in the `except` block,
     `app/campaigns.py:293-296`, stored at line 305: attempts add `cost` into `spent["cost"]`; an attempt without `cost`
     adds its estimate).
   - Compare backfill (`compare.py:149`) unchanged: still only fills a stored cost of 0/empty.
7. **Upstream errors** —
   - `run_direct` and `judge.call_api` (`app/judge.py:269`) treat a chunk with a top-level `error` object or
     `finish_reason == "error"` as a failure: `RuntimeError("upstream error: <message[:300]>")` / `JudgeError(...)`,
     carrying the billed usage/cost seen so far. Text received before the error is discarded.
   - Proxy, model calls only (`is_chat`, `app/proxy.py:53-54`; `GET models` and any other path neither set nor clear
     anything): each chat call gets a sequence number when it is SENT; its outcome is recorded when its terminal frame
     is PARSED and before that line is yielded — `failed` for an error chunk (Chat: top-level `error` or
     `finish_reason: "error"`; Responses: `response.status == "failed"` — the documented signal — plus `type` in
     `{"error", "response.failed"}` as seen in OpenRouter's SDK examples) or an upstream 401/402, `ok` for a normal
     terminal frame (`finish_reason` other than `error`, `response.completed`, or `response.incomplete`, which carries
     usage and is a truncation, not an upstream failure — its cost is counted); a client disconnect records nothing. Other HTTP errors (400, 500, …) are NOT recorded as
     `failed`, so today's Scaleway/Ollama behaviour (a run whose deliverable was written is kept) is unchanged (P7).
   - `run_cli`: if the highest-numbered chat call with an outcome is `failed`, an apparent success becomes an error
     ("the model's last call failed upstream: <message>"), and every harness failure message gets `; last upstream
     error: <message>` when one was recorded. So a harness that prints a cut-off answer is never stored (and shared) as
     a success.
8. **Safe harness alias** — `run_cli` maps `{model}` to `harness_model_id(model)` (one function, `app/runner.py`): for
   `api: ollama` models it returns the id unchanged (Ollama `hf.co/…` ids render exactly as today); for the other models
   it returns `re.sub(r"[^A-Za-z0-9._:-]", "_", id)` (Scaleway ids have no `/`, so they are unchanged too), then asserts the result fully matches
   `^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$` and raises `Unavailable` otherwise (no leading `-`, so no argument injection
   into exec args; the set is safe in every JSON/TOML/YAML/env template of `config/harnesses.yaml`). The alias
   exists ONLY inside the harness's files/args/env; runs, the DB and shared files keep the real id; the proxy never maps
   the alias back — it already forces the run's upstream id (`app/proxy.py:57`). For `GET …/models` through the proxy,
   when alias ≠ id the proxy appends `{"id": alias, "object": "model", "owned_by": "bench"}` to the upstream `data`
   list so a harness that validates its model name still finds it. `collector.start` stores the alias.
9. **Readable, body-free account errors** — one helper `runner.upstream_error(model, status) -> str` for HTTP 401 →
   "{0} refused the API key (HTTP 401): check {1} in .env, then restart the app" and HTTP 402 → "no {0} credits left
   (HTTP 402): top up your account, then re-run the failed runs" ({0} = provider label, {1} = key env). Used:
   - by `run_direct` (HTTP ≥ 400 path, `app/runner.py:83-84`) instead of the upstream body;
   - by the PROXY, which replaces the upstream body it returns to the harness with
     `{"error": {"code": <status>, "message": <fixed text>}}` for 401/402 on EVERY relayed path, in both the streaming
     (`app/proxy.py:130`) and non-streaming (`app/proxy.py:113`) branches, and replaces the message of a mid-stream
     error chunk whose `error.code` is 401 or 402 with the same fixed text before yielding it (CTO ruling E) — so a harness that prints its error cannot copy OpenRouter's 402
     text (observed, not documented, to state how many tokens the account can still afford) into its output, which `run_cli` stores
     (`app/runner.py:500`) and which is shared publicly (`app/api/team.py:50-52`).
   Every other error is ALSO reduced to its minimum, because OpenRouter error JSON carries `error.metadata` that can
   echo request content (403 moderation `flagged_input`: up to 100 characters of the prompt, or of a local file a harness
   read; `metadata.raw`: the upstream's raw error; 429 `metadata.headers`): the proxy rebuilds every relayed error body
   (pre-stream status ≥ 400 and mid-stream error chunks) as `{"error": {"code": <code>, "message": <message[:300],
   control characters removed>}}` (+ `choices: [{"finish_reason": "error"}]` for chunks) and drops every other key;
   `run_direct` stores `HTTP <code> : <error.message[:300]>` when the body is JSON with `error.message`, and today's
   raw `HTTP <code> : <body[:500]>` only for a non-JSON body (Scaleway errors stay readable). A Responses error
   `code` can be a string (`"server_error"`), so 401/402 detection uses the HTTP status, and a mid-stream chunk uses its
   numeric `error.code` when it has one. The `text` section of `i18n-fr.js` gets the two
   messages with `{0}`/`{1}` placeholders (`app/static/js/i18n/i18n.js:39-52` matches whole texts with placeholders);
   an error prefixed `[essai N]` or joined over several attempts stays in English in French mode, as run errors do
   today — `tests/test_i18n.py` only checks placeholders and non-empty values of `text` entries (`tests/test_i18n.py:105-119`),
   not that each server message has one, so no coverage of the new messages is claimed.
10. **Provider of a model id** — `cloud.provider_labels(s) -> dict[id, label]` from catalog models (catalog label wins),
   then `models.yaml` entries with `provider`, then `data/cloud-models.json`. Used by:
   - `app/api/usage.py`: reads the catalog through `providers()` (no direct YAML read); `m["provider"]` per model
     (`None` when unknown); `cloud` = paid or id in the map. `eur_to_usd` and the € KPI stay (an OpenRouter block has
     no rate, so `usage.py:38` keeps Scaleway's; the rate is a plain $→€ rate, valid for OpenRouter dollars too).
   - `app/api/leaderboard.py:135`: `local` = any run has VRAM/RAM data, OR the id is an `api: ollama` model of this
     PC (`load_models`), OR it starts with `hf.co/`, OR (`":"` in id AND id not in the provider map AND the part after
     the last `:` is not an OpenRouter variant tag: `free|beta|thinking|nitro|floor|extended|exacto|online|tee|batch`).
     Each entry gains `provider` (label or `None`); `app/static/js/pages/leaderboard.js:47` shows it instead of the
     generic "Cloud API" (fallback kept), so the same model on Scaleway and on OpenRouter reads as two distinct rows.
     The OpenRouter label carries the title "OpenRouter: the upstream host may differ between answers".
   - Duplicate model ids inside `config/cloud-catalog.yaml` are dropped by `providers()` (the first occurrence in file
     order wins; one warning per catalog load, not per request; never a raise, so a typo cannot take the cloud pages down), and a CI test fails on any
     duplicate in the real file (Guard 1).
11. **Harness environment without secrets** (deepen-plan security pass) — one helper `runner.child_env()` used by
   `run_cli` (`app/runner.py:476-485`, which today passes `**os.environ`, so `SCW_SECRET_KEY` and `UPSTREAM_API_KEY`
   already reach every harness, judge runs included via `app/judge.py:329`): `os.environ` minus every provider
   `key_env` of the catalog, every `requires_env` of `config/models.yaml` and `config/judge.yaml`, `UPSTREAM_API_KEY`,
   and any variable whose value equals one of those key values. Residual (README + Encryption Posture): an agent runs
   as the same OS user, so it can still read `.env` or `/proc/<app pid>/environ`; a separate uid or sandbox per run is
   out of scope.
12. **Proxy hardening** (deepen-plan security pass) — the proxy relays only `POST chat/completions`, `POST responses`,
   `GET models` and `GET models/<id>`; any other path or method, or a path containing `..` after decoding, gets
   `404 {"error": {"code": 404, "message": "path not relayed by the benchmark proxy"}}` without calling upstream (an
   OpenRouter key otherwise reaches `/key`, `/credits` and uncounted `/completions`). `live_models`, `run_direct`,
   `judge.call_api` and the proxy never set `follow_redirects=True`; `providers()` treats a provider whose expanded
   `base_url` is not `https://` (loopback excepted, for tests) as keyless and logs a warning.
13. **Secret scrub before storing and sharing** — `share.scrub_secrets(text)` replaces every configured key value of 8+
   characters (provider `key_env`s, judge keys, `UPSTREAM_API_KEY`) with `[redacted key]` and applies
   `sk-or-v1-[0-9a-f]{20,}`; it runs on `runs.error` / `runs.response` before they are written
   (`app/campaigns.py:288-322`) and after `scrub_home` in `_share_payload` (`app/api/team.py:33-58`).

### UI (existing screens, copy + one tag; no new surface)

- New campaign › Models: group row "Cloud · Scaleway" → "Cloud" (each row already shows `m.provider`,
  `new-run.js:56`); intro "Local with Ollama (free) or cloud with Scaleway or OpenRouter (paid)."; empty note lists
  every provider key env (`SCW_SECRET_KEY` or `OPENROUTER_API_KEY`) and says to restart the app; paid note "Never
  checked by default: every run uses paid tokens." (the Scaleway free-million remark moves to the README); a cloud row
  shows its price ("OpenRouter · $0.15 / $0.60 per M tokens · added by search"; "price not published" when unknown)
  from new `price_in`/`price_out` fields of `/api/catalog` models (`app/api/catalog.py:56-62`); the full text is in the
  row `title` when the maker cell cuts it.
- Added-but-hidden models: `/api/catalog` returns `hidden_cloud: [{provider, key_env, count}]` (models added by search
  whose key is unset); the Cloud group shows "2 OpenRouter model(s) added, hidden until OPENROUTER_API_KEY is in .env
  and the app is restarted." — so Add without a key is never a silent dead end.
- Cloud search: placeholder "Search a cloud model (mistral, qwen, gpt-oss…)", aria-label "Search a cloud model";
  status = one `<div>` per provider in `#cloud-st` ("Scaleway · live list · key set"; "OpenRouter · live list · no
  key: add OPENROUTER_API_KEY to .env, then restart the app, to run these models"), state word + colour (`--success`
  / `--warning`), wrapping at 390 px; each result shows a neutral `.tag` with the provider (never `.tag.h`, gold is
  reserved) and `$` prices per million tokens (`price_in`/`price_out`); `overflow-wrap:anywhere` on `.cres-body code`,
  `white-space:nowrap` on "Already listed" (`app/static/css/pages/new-run.css`); results stay capped at 60.
- New campaign warning (`app/static/js/ui/router.js` `harnessWarning()`, commit 4e8801b): insert, after the sentence
  about a model alone and before "Only run harnesses…", the CLO-drafted sentence: "Online models also send the
  prompts, and any file a harness reads, to their provider: Scaleway in Paris, or OpenRouter, which forwards each
  request to a model provider it chooses, often outside the EU." The `T()` key is the whole text: replace the old
  `i18n-fr.js` entry with the new full text (French drafted by the CLO: "Les modèles en ligne envoient aussi les
  prompts, et tout fichier lu par un harnais, à leur fournisseur : Scaleway à Paris, ou OpenRouter, qui transmet
  chaque requête à un fournisseur de modèle de son choix, souvent hors de l'UE.").
- Usage tab (`usage.html`, `usage.js`, `app/static/css/pages/usage.css`): "Spent on Scaleway" → "Spent on cloud APIs";
  the KPI keeps "≈ €" (rate from the API); its sub-line, computed in `usage.js` by grouping `models[]` by `provider`,
  lists run costs per provider plus the AI-judge cost side by side ("Scaleway $8.10 · OpenRouter $3.90 · AI judge
  $0.40"; paid runs of unknown provider go under "Cloud") so they add up to the headline; per-model tag = provider label
  (`T\`${p}, price unknown\`` with `.tag.w` when unpriced; "Cloud" when the provider is unknown); chart titles "Cloud
  cost by person" / "Cloud cost by model"; the other Scaleway strings change too: `usage.html:6` page-sub "…money spent
  on Scaleway…" → "…money spent on paid cloud APIs…", `usage.html:36` "A paid model runs on Scaleway." → "A paid model
  runs on a cloud API.", `usage.js:127` `T("Scaleway cost")` → `T("Cloud cost")`, `usage.js:269` `T("Estimated from
  Scaleway's prices.")` → `T("Estimated from the providers' prices.")`; the second and third sentences of the costs
  note (`usage.html:43`, the first sentence about failed runs stays) become "Costs are in $: OpenRouter reports the cost of each
  call; Scaleway costs are estimated from its € price list (rate in config/cloud-catalog.yaml)."
- Judge help text and `criteria.js:63` keep "Scaleway" (judges stay on Scaleway).

## Technical Considerations

- **Security (P3):** the key is read from the environment only (`cloud._key`), never written to
  `data/cloud-models.json` (existing test asserts it; extend to OpenRouter) and never sent with the public `/models`
  call when absent. Harnesses keep `OPENAI_API_KEY=x` AND, new, get an environment without any provider key (item 11; today
  `app/runner.py:476-485` passes `**os.environ`, so `SCW_SECRET_KEY` already reaches harnesses). Live-list strings
  (`name`, ids) are untrusted: `_ID` regex for ids, `esc()` for every label in JS, label length capped (100 chars).
- **Benchmark comparability:** one OpenRouter id can be served by several upstreams (quantization differs).
  Mitigation in scope: curated entries must list `seed`, `max_tokens` and `temperature` in `supported_parameters`
  (a union across upstreams, so this reduces but cannot prevent a dropped parameter), and an optional per-entry
  `extra_body.provider` pin (`order`/`only`). `require_parameters: true` was dropped at plan review: direct runs always
  send `seed` (`app/campaigns.py:280`), so it would make many models unroutable for direct runs only. Residual
  (documented in DATA_SCIENCE.md, README and the leaderboard tooltip): answers of one id may come from different
  upstreams.
- **Performance:** the OpenRouter live list is ≈950 KB, fetched at most every 10 min, only when the search box is used
  (`live_models` is called from `/api/cloud/search` and `/api/cloud/add`, never from `load_models`). Timeout 10 s
  unchanged. Parsing 473 records is negligible.
- **Compatibility:** Scaleway rows, `in_eur`, `eur_to_usd`, stored costs and shared files are unchanged.
  `data/cloud-models.json` entries without `provider` metadata still load. `stream_options.include_usage` is still sent
  (no effect on OpenRouter, needed by Scaleway/Ollama).
- **SSE comments:** `: OPENROUTER PROCESSING` lines are skipped by `run_direct`/`call_api` (`startswith("data:")`) and
  relayed verbatim by the proxy (valid SSE; harness parsers ignore comments).

## Implementation Phases

### Phase 1 — Generic backend capabilities (no OpenRouter entry yet)

1.1 `app/cloud.py`: `_price`, `known_prices` via `_price`, `to_model` (images, `max_output`, `extra_body`, cap),
    `provider_labels`, duplicate-id drop + warning in `providers()`, required `CloudIn.provider`.
1.2 `app/cloud.py`: `live_models` (public flag, metadata parse, `exclude`), search items with `provider_label`,
    `price_in`/`price_out` ($), status for EVERY provider; add-time snapshot; 503 when the list is unreachable.
1.3 `app/runner.py`: `extra_body` merge, per-call cost and mid-stream error in `run_direct`; `upstream_error`;
    `harness_model_id` in the `run_cli` mapping (`app/runner.py:446-532`); `extra["cost_usd"]` / `e.usage["cost"]`
    from the collector; collector fields `cost`, `alias`, `calls_seq`, `outcomes`; `runner.child_env()` (item 11);
    `harness_mapping()` extracted so AC9b tests the function `run_cli` calls; JSON `error.message` in direct errors.
1.4 `app/proxy.py`: path allowlist (item 12); `strip_body` then `extra_body` merge; per-call cost; chat-only outcome
    recording before yield (Chat + Responses failure shapes); 401/402 fixed bodies and every other error body rebuilt
    from `code` + `message` on both paths and in mid-stream chunks; alias appended to `GET models` lists.
1.5 `app/campaigns.py`: `run_cost` helper at lines 305 and 322; `spent["cost"]`; the model-not-found message
    (`app/campaigns.py:220`, French today, English in `i18n-en.js` `srv`) becomes English "model {0} not found:
    removed from Ollama, config/models.yaml or the cloud models, or its API key is missing in .env" (French entry in
    `i18n-fr.js` `text`; the old French `srv` key at `i18n-en.js:673` STAYS, since stored and shared runs still carry the
    French text).
1.5b `app/share.py` `scrub_secrets` + `app/api/team.py` `_share_payload`; scrub before `runs.error`/`runs.response`
    are written in `app/campaigns.py` (item 13).
1.6 `app/judge.py`: mid-stream error in `call_api` (`app/model_summary.py:111` calls it too and inherits the fix).
1.7 `app/api/usage.py` (provider per model, catalog through `providers()`), `app/api/leaderboard.py:135`,
    `app/api/catalog.py` (`price_in`/`price_out`, `hidden_cloud`, snapshot labels in `model_labels()`).

### Phase 2 — OpenRouter entry and configuration

2.1 `config/cloud-catalog.yaml`: OpenRouter provider block + curated models (prices/ctx from the live list, dated).
2.2 `.env.example`: `OPENROUTER_API_KEY=` and `OPENROUTER_BASE_URL=` with English comments (existing French comments
    stay) and the same "never commit" warning.
2.3 `app/main.py:93` comment ("Cloud models search (Scaleway, OpenRouter)").

### Phase 3 — UI and translations

3.1 `app/static/pages/new-run.html`, `app/static/js/pages/new-run.js`, `app/static/css/pages/new-run.css`.
3.2 `app/static/pages/usage.html`, `app/static/js/pages/usage.js`, `app/static/css/pages/usage.css`.
3.3 `app/static/js/pages/leaderboard.js` (provider label), `app/static/js/ui/router.js` (warning sentence).
3.4 `app/static/js/i18n/i18n-fr.js`: French for every new English string (`js`, `html`, `text`); remove keys whose
    English text no longer exists in the code (`tests/test_i18n.py` does not catch stale keys).

### Phase 4 — Docs

4.1 `README.md` (French section "Modèles en ligne"): add, after the Scaleway paragraph, the CLO-drafted English
    paragraph: "**Online models (OpenRouter, paid)**: add `OPENROUTER_API_KEY=…` to `.env`, then restart. OpenRouter
    (United States) forwards each request to a model provider it chooses, often outside the EU. Sent: the DoctoAnimo
    context, the benchmark prompt and, through a harness, any file the agent reads on this computer. Every request
    asks OpenRouter (`data_collection: deny`) to route only to providers whose stated policy is not to store or train
    on prompts: a routing preference, not a guarantee. The AI judge stays on Scaleway." Then one English sentence
    each: every teammate uses their own key and credits (each person is OpenRouter's customer); `:free` and `:online`
    variants are not offered; costs are those reported by OpenRouter; the Codex harness (Responses API) is untested
    against OpenRouter. The Scaleway free-million remark moves here from the New campaign note. Existing French prose
    stays (CONTRIBUTING rule 4).
4.2 `docs/DATA_SCIENCE.md` §5: cost source per call (`usage.cost` when reported, else tokens × price; € × rate for
    Scaleway, $ for OpenRouter), the mixed-upstream limit, the backfill rule unchanged, and the leaderboard `local`
    rule (a namespaced Ollama id such as `user/model:tag` with no VRAM data and unknown to this PC reads as local only
    when its `:` suffix is not an OpenRouter variant tag).

### Phase 5 — Tests (written alongside each phase; listed in `## Test Scenarios`)

## Files to Edit

- `config/cloud-catalog.yaml` — OpenRouter provider block, curated models.
- `app/cloud.py` — prices, live metadata, exclude, snapshot, provider labels, duplicate drop, per-provider status,
  required `CloudIn.provider`.
- `app/runner.py` — `extra_body`, per-call cost, mid-stream error, `upstream_error`, harness alias, collector fields.
- `app/proxy.py` — `extra_body`, per-call cost, chat-call outcomes, 401/402 body replacement, alias in `/models`.
- `app/campaigns.py` — `run_cost` for success and failure; model-not-found message.
- `app/judge.py` — mid-stream error in `call_api`.
- `app/api/usage.py` — provider per model, catalog through `providers()`.
- `app/api/leaderboard.py` — `local` rule, `provider` per entry.
- `app/api/catalog.py` — `price_in`/`price_out`, `hidden_cloud`, snapshot labels.
- `app/main.py` — comment.
- `app/share.py` — `scrub_secrets`; `app/api/team.py` — applies it in `_share_payload` (item 13).
- `app/static/pages/new-run.html`, `app/static/js/pages/new-run.js`, `app/static/css/pages/new-run.css`.
- `app/static/pages/usage.html`, `app/static/js/pages/usage.js`, `app/static/css/pages/usage.css`.
- `app/static/js/pages/leaderboard.js` — provider label instead of "Cloud API".
- `app/static/js/ui/router.js` — one sentence added to the harness/online-model warning.
- `app/static/js/i18n/i18n-fr.js` — translations (the old French `srv` key in `i18n-en.js` stays for stored runs).
- `.env.example`, `README.md`, `docs/DATA_SCIENCE.md` — docs.
- `tests/test_cloud_models.py` (URL-routed fake, required `provider`, Guard 1 tests), `tests/test_run_direct.py`,
  `tests/test_usage.py`, `tests/test_judge.py`, `tests/test_leaderboard.py`, `tests/test_e2e.py` (fake upstream:
  `RECEIVED` bodies, `GET /v1/models`, `GET /v1/models/{id}` → 404, `POST /v1/responses`, `case=` branches `err401`,
  `err402`, `err-chunk`, `err-chunk-402`, `http500`, `cost=<x>`, `nocost`, `err403-meta`; three campaign-level cases
  only: AC9d (i), AC5/AC6 cost storage, scenario 9's failure path), `tests/fake_agent.py` (`FAKE_AGENT_STEPS` JSON
  list of requests, line-by-line stream reading that stops at `[DONE]`, prints `HTTPError` bodies and stream lines
  containing `"error"`, dumps its environment, copies harness config files into `seen-config.txt`, writes
  `index.html` and exits 0 unless `FAKE_AGENT_EXIT` is set).

Indirectly affected, no edit: `app/model_summary.py` (calls `judge.call_api`).

## Files to Create

- `tests/test_openrouter.py` — live-list parsing (one fixture record per rejection rule), add snapshot, `extra_body`,
  per-call cost, alias template rendering over every harness, `upstream_error`. Fixture data inlined (no network).

## Alternative Approaches Considered

| Approach | Why not |
|---|---|
| Provider-adapter layer (class per provider) | Both providers are OpenAI-compatible; the existing loop + data fields cover the differences (CTO F1). |
| Store OpenRouter $ prices in `in_eur` with `eur_to_usd: 1` | Misleading field names; breaks the "€ HT" comment contract of the catalog. |
| Estimate OpenRouter cost from list price only | Upstream price varies per request; live-only models would record $0 (CTO F3). |
| Re-read live metadata at model-load time | Makes `load_models` (hot path) network-dependent; lost on restart (CTO F4). |
| `provider` column in `runs` and shared files | Schema + public file-format change; older teammates' files lack it anyway (CTO F8). |
| Rely on OpenCode splitting `bench/vendor/model` at the first slash | Unverifiable with the fake agent; 8 harnesses parse `{model}` differently (CTO F11). |
| Keep `:free` variants | Rate-limited (failures that are not the model's fault) and prompt-logging, conflicts with `data_collection: deny` (CTO F5). |

## Open Code-Review Overlap

None (`gh issue list --label code-review --state open` returned `[]` on 2026-12-17).

## User-Brand Impact

- **If this lands broken, the user experiences:** a campaign on an OpenRouter model that records wrong costs in the
  Usage tab, a cut-off answer stored as a success, or an OpenRouter model shown as "local, free" on the leaderboard —
  all pushed to the shared `resultats` branch and seen by the whole team.
- **If this leaks, the user's money is exposed via:** the `OPENROUTER_API_KEY` (paid credits) reaching a harness
  process (agent with a shell), `data/cloud-models.json`, logs, or the public `resultats` branch.
- **Brand-survival threshold:** `aggregate pattern`
- **Threshold decision (challengeable):** internal team tool with no end users outside the team; a leaked key is a
  bounded credit loss revocable in the OpenRouter dashboard, and existing tests already pin the fake-key rule — not a
  single-user brand incident, but repeated wrong costs would erode trust in the shared results.

## Observability

```yaml
liveness_signal:
  what: "/api/cloud/search returns one status record per provider (key set, live list reachable, error text)"
  cadence: "on every search in the New campaign page (live list cached 10 min)"
  alert_target: "status line under the cloud search box (New campaign page)"
  configured_in: "app/cloud.py (search route) + app/static/js/pages/new-run.js (cloudSearch)"
error_reporting:
  destination: "the run's error field in the local SQLite database (runs.error), shown in the run detail and History"
  fail_loud: "run status error with the fixed 401/402 text ('OpenRouter refused the API key (HTTP 401)…' / 'no OpenRouter credits left (HTTP 402)…', no upstream body), 'HTTP 429 : <message>', 'upstream error: <message>' or 'the model's last call failed upstream: <message>'"
failure_modes:
  - mode: "OpenRouter key missing or rejected"
    detection: "search status 'no key' line; run fails with the fixed 'refused the API key (HTTP 401)' text"
    alert_route: "New campaign status line and failed run in History"
  - mode: "no credits left"
    detection: "run fails with the fixed 'no OpenRouter credits left (HTTP 402)' text; the upstream body (account balance) is never stored"
    alert_route: "failed run in History and live campaign view"
  - mode: "upstream error after HTTP 200 (mid-stream)"
    detection: "chunk with top-level error or finish_reason error -> run_direct raises 'upstream error: ...'"
    alert_route: "failed run in History"
  - mode: "live list unreachable"
    detection: "search status shows the provider error text; catalog entries still listed"
    alert_route: "New campaign status line"
logs:
  where: "data/ app log of the local server (start.sh) and runs.error in data/bench.sqlite"
  retention: "kept until the user deletes the campaign or the data folder"
discoverability_test:
  command: grep -c "key_env: OPENROUTER_API_KEY" config/cloud-catalog.yaml
  expected_output: "1"
```

## Encryption Posture

```yaml
at_rest:
  - store: ".env (OPENROUTER_API_KEY), existing local file, git-ignored"
    mechanism: plaintext-exception
    evidence: ".gitignore lists .env; key read via os.environ in app/cloud.py _key()"
    defends_against: "accidental commit (gitignore), exposure through the harness environment (fake key OPENAI_API_KEY=x, provider keys removed by runner.child_env)"
    does_not_defend: "another local user or process able to read the user's home folder, including an agent run by a harness under the same OS user, which can read .env or /proc/<app pid>/environ"
    disclosed_as: ".env.example comment: never commit, paid key"
    live_verification: "tests/test_cloud_models.py asserts the key never lands in data/cloud-models.json"
  - store: "data/cloud-models.json (model ids + public price snapshot, no secret)"
    mechanism: plaintext-exception
    evidence: "only public catalog metadata is written (app/cloud.py _save)"
    defends_against: "n/a secret-free by construction; the test asserts the key string is absent"
    does_not_defend: "tampering by a local user (values are type-checked on load)"
    disclosed_as: "comment in config/cloud-catalog.yaml"
    live_verification: "tests/test_openrouter.py asserts key absence and snapshot type checks"
in_transit:
  - connection: "app -> https://openrouter.ai/api/v1 (chat/completions, models)"
    tls: "HTTPS via httpx"
    cert_verification: on
    does_not_defend: "OpenRouter and the upstream provider it routes to can read prompts and answers"
    disclosed_as: "README Modèles en ligne section + New campaign warning sentence"
exception:
  justification: "local single-user desktop app; .env is the repo's established secret store for paid keys (SCW_SECRET_KEY already lives there)"
  tracking_issue: "none — pre-existing posture for SCW_SECRET_KEY, unchanged by this plan"
  reevaluate_when: "the app is deployed for several users on one host"
  expires_on: "2027-12-31"
```

## Architecture Decision (ADR/C4)

### ADR

This repository has no ADR corpus and no C4 model (`knowledge-base/engineering/` is absent; architecture lives in
`README.md`, `CONTRIBUTING.md`, `docs/DESIGN.md`, `docs/DATA_SCIENCE.md`). The decision (second OpenAI-compatible
provider through the existing data-driven `providers:` list; measured cost first; snapshot of live metadata at add
time; harness alias) is recorded where this repo records architecture: the provider comment block in
`config/cloud-catalog.yaml`, `README.md` (online models), `docs/DATA_SCIENCE.md` §5 (cost), and
`knowledge-base/project/specs/feat-one-shot-openrouter-provider/decision-challenges.md` (CTO rulings).

### C4 views

No C4 files exist to update (checked: no `*.c4` in the repository). External systems touched: OpenRouter API (new),
upstream model providers behind OpenRouter (new, indirect), Scaleway API (unchanged). Actors unchanged (team member
running the app locally). The new external edge is documented in README.

### Sequencing

All in this PR.

## Guard Contract

### Guard 1 — No model id listed by two catalog entries

**Property.** Every model id in `config/cloud-catalog.yaml` appears in exactly one provider's `models:` list once, so
the catalog part of the id → provider map (used by the Usage tab, the leaderboard and `known_prices()`) is
unambiguous; for an id also present in `config/models.yaml` or `data/cloud-models.json`, the catalog label wins.

**Assembly.** The single runtime chokepoint is `app/cloud.py:providers()` — every consumer (`known_prices`,
`provider_labels`, `user_models`, `/api/cloud/search`, `app/api/catalog.py:model_labels`, `app/api/usage.py`) reads the
catalog through it; `app/api/usage.py:cloud_catalog()` is changed to call it instead of re-reading the YAML. At
runtime `providers()` keeps the first occurrence in file order, drops later duplicates and logs one warning per load (no raise: a typo must not take the cloud pages down).
The CI gate is `tests/test_cloud_models.py::test_catalog_ids_unique`, which loads the REAL file and fails on any
duplicate. `data/cloud-models.json` entries are keyed `(provider, id)` and re-validated against catalog provider ids
in `user_models()`.

**Mutation matrix.**

| # | Mutation (edit that must drive the guard RED) | Expected |
|---|---|---|
| 1 | Add the Scaleway id `gpt-oss-120b` to the OpenRouter `models:` list | `test_catalog_ids_unique` fails |
| 2 | Duplicate an id inside the SAME provider's list (second member after a compliant first) | `test_catalog_ids_unique` fails |
| 3 | Remove the drop from `providers()` (guard dispatch gone) | `test_duplicate_id_dropped` (fixture catalog with a duplicate: asserts the later entry is absent and a warning is logged) fails |
| 4 | Move `usage.py` back to a direct YAML read | `test_usage_reads_catalog_through_providers` (monkeypatched `providers`) fails |

Harness rows: (H1) delete the duplicate from the `test_duplicate_id_dropped` fixture → the test fails because it asserts
the warning was logged; (H2) must-PASS input: the real `config/cloud-catalog.yaml` with both providers loads with no
warning (ids differ by shape: Scaleway ids have no `/`, OpenRouter ids are all `vendor/…`).

**Anchor.** The check compares values inside one file; no stored hash. A weakening needs the guard code and its test to
change in the same diff, which review sees.

## Domain Review

**Domains relevant:** Engineering, Legal, Product

### Engineering

**Status:** reviewed
**Assessment:** `soleur:engineering:cto` ruled forks F1-F12 (rows in
`knowledge-base/project/specs/feat-one-shot-openrouter-provider/decision-challenges.md`): extend the existing provider
list, USD fields, measured `usage.cost`, public live list + add-time snapshot, exclusions, no attribution headers,
mid-stream errors fail the call, id → provider map with a duplicate-id guard, no defaults, `data_collection: deny`
everywhere (`require_parameters` on direct calls was later dropped at plan review, see decision-challenges.md),
harness alias. Extra risks it raised are folded in: output-length
cap from `max_completion_tokens`, alias listed in proxied `GET /models`, key state shown separately from live state,
disclosure texts. The scoped advisor consult narrowed the alias to non-Ollama models and asked for a template-render
test over every harness (AC9b) and a streamed-usage cost test (scenario 8b).

### Legal

**Status:** reviewed
**Assessment:** `soleur:legal:clo`: no separate risk acceptance needed. The benchmark data is fictional and public,
the only personal-data path is incidental harness file access (already disclosed), and each user opts in with their
own key. Conditional on: the drafted warning sentence and README paragraph shipping (both quoted verbatim in this
plan), `data_collection: deny` on both the direct and proxy paths with tests (AC6, AC7), `:free` excluded (AC3), and
the judge staying on Scaleway. `data_collection: deny` is described as "a routing preference, not a guarantee".

### Product/UX Gate

**Tier:** blocking (mechanical UI-surface override: `app/static/pages/new-run.html` and `usage.html` match `**/*.html`;
the change itself is copy, one tag, status lines and a price in existing rows)
**Decision:** reviewed
**Agents invoked:** soleur:product:spec-flow-analyzer, soleur:product:cpo, soleur:product:design:ux-design-lead
**Skipped specialists:** none
**Pencil available:** yes

#### Findings

- Wireframes: `knowledge-base/product/design/new-campaign/cloud-providers.pen` with PNGs in
  `knowledge-base/product/design/new-campaign/screenshots/` (`01-models-cloud-search-desktop.png`,
  `02-models-cloud-no-key-desktop.png`, `03-models-cloud-search-390.png`, `04-usage-cloud-spend-desktop.png`,
  `05-usage-cloud-spend-390.png`). Wireframes ready for async review (headless pipeline). Implementer notes adopted:
  one `<div>` per provider in `#cloud-st` with a state word + colour ("key set" `--success`, "no key:" `--warning`)
  that wraps at 390 px; provider tag = neutral `.tag` (never `.tag.h`, gold is reserved); `overflow-wrap:anywhere` on
  `.cres-body code`, `white-space:nowrap` on "Already listed"; the maker cell keeps the full text in the row `title`
  when it is cut; "price unknown" tag uses `.tag.w`; the KPI sub-line lists provider run costs and the AI-judge cost
  side by side ("AI judge $0.40", not "of it"), and they add up to the headline.
- CPO (verdict go): show the provider on leaderboard rows (folded), curated catalog = open-weight only (folded),
  upstream variance surfaced (tooltip + docs), keep a € figure for Scaleway (folded), say who owns the key (README,
  folded), cost estimate before launch (deferred, operator scope row).
- Spec-flow: 20 gaps; folded the two P0s (harness run whose last upstream call failed is an error; 401/402 messages
  fixed and body-free so shared failures leak no account balance), and P1s 3, 4, 7 (401/402), 9, 10, 11, 13, 16.
  Deferred rows (campaign early-stop on 401/402, key-validity check, P2 polish) are in `decision-challenges.md`.

## Scope Check

### Ask Mapping

| # | User ask (verbatim) | Plan item | Status |
|---|---------------------|-----------|--------|
| 1 | "add support for openrouter" | Phase 2 (catalog entry, env), Phase 1 (generic capabilities it needs) | mapped |
| 2 | "in addition to scaleway" | P7, Scaleway rows/tests unchanged, Scaleway stays first provider | mapped |
| 3 | "as an alternate provider to run AI models" | Phase 1.3/1.4 (direct + harness runs), Phase 3 (selection UI), Phase 1.7 (costs in Usage) | mapped |

### Plan-Item Provenance

| Plan item | User words cited (verbatim quote) | Verdict |
|-----------|-----------------------------------|---------|
| `config/cloud-catalog.yaml` OpenRouter block | "add support for openrouter" | asked |
| `.env.example`, `README.md` setup | asks 1–3 | asked |
| `app/cloud.py` USD prices, live metadata, snapshot | — | inferred — justification: OpenRouter publishes $ prices and hundreds of live-only models; without them every added model records $0 (P4) |
| `app/runner.py` / `app/proxy.py` measured cost | — | inferred — justification: OpenRouter's price varies by upstream; list price × tokens is wrong (P4, CTO F3) |
| `extra_body` merge (`data_collection: deny`) | — | inferred — justification: harness runs can read user files; CLO condition (deny on direct and proxy paths, tested), CTO F10 |
| Mid-stream error handling (runner, judge) and proxy chat-call outcomes | — | inferred — justification: OpenRouter reports upstream failures after HTTP 200; otherwise a cut answer is stored as success (P6, CTO F7, spec-flow P0-1) |
| 401/402 fixed messages + proxy body replacement | — | inferred — justification: run errors are shared publicly (`app/api/team.py:50-52`) and OpenRouter's 402 text reveals the account balance (P3-adjacent, spec-flow P0-2, both review panels) |
| `hidden_cloud`, row prices, 503 on unreachable list | — | inferred — justification: spec-flow P1 dead ends (Add without key, cost visibility); a plan-review dissent to cut them is recorded in decision-challenges.md |
| Harness model alias + proxy `/models` alias | "as an alternate provider to run AI models" | inferred — justification: OpenRouter ids contain `/`, which harness configs parse differently (CTO F11) |
| `provider_labels`, usage per provider, leaderboard `local` fix | "in addition to scaleway" | inferred — justification: Scaleway is hard-coded in labels/rates; an OpenRouter `:variant` id reads as local (P5) |
| Duplicate-id guard | — | inferred — justification: the id → provider map is only sound if ids are unique (CTO F8 condition) |
| UI copy + i18n | "in addition to scaleway" | inferred — justification: CONTRIBUTING requires English UI + French translation for every new text |
| `docs/DATA_SCIENCE.md` §5 | — | inferred — justification: CONTRIBUTING "Every calculation … Add yours there" (cost method changes) |
| `tests/test_openrouter.py` + test updates | — | inferred — justification: CONTRIBUTING workflow step 3 (tests run in CI) |

### Split Assessment

- Subsystems touched: 6 — `app`, `config`, `tests`, `docs`, `README.md`, `.env.example`
- Planned files: 35 code/test/doc files (33 edited — incl. 3 CSS/JS, `app/share.py`, `app/api/team.py` and
  `tests/fake_agent.py` added after review — 1 created, 1 indirectly affected) + 10 pipeline artifacts (plan, 3 spec
  files, 1 `.pen`, 5 PNGs) | Estimated changed lines: ≈900 — Phase 1 backend ≈380 (cloud.py 120,
  runner.py 90, proxy.py 90, campaigns.py 20, judge.py 15, usage/leaderboard/catalog 45), Phase 2 config ≈40, Phase 3
  UI + i18n ≈170, Phase 4 docs ≈40, tests ≈270
- Thresholds: >= 4 subsystem roots OR > 25 planned files OR > 800 estimated lines
- Recommendation: single PR — reason: the subsystem-root, file-count and line thresholds fire only because CONTRIBUTING requires tests,
  docs and `.env.example` to change with the code; the code change spans `app` + `config`, and a provider-agnostic
  first PR would ship capabilities (USD prices, public live list, alias) with no consumer. Phases land as separate
  commits so review can read them in order.

## Acceptance Criteria

- [x] AC1 With `OPENROUTER_API_KEY` unset or blank, `load_models()` returns no model whose `provider` is `OpenRouter`;
      with it set, user-added OpenRouter models appear with `api: openai`, `base_url` = `OPENROUTER_BASE_URL` or
      `https://openrouter.ai/api/v1`, `api_key` = the env value (`tests/test_openrouter.py`). Hidden case: `SCW_SECRET_KEY` set, OpenRouter unset;
      shown case: `SCW_SECRET_KEY` deleted, OpenRouter set; `"  "` counts as unset; `OPENROUTER_BASE_URL` is always
      `delenv`-ed first.
- [x] AC2 `/api/cloud/search` without any key returns OpenRouter catalog + live items with `$` prices, sends the
      OpenRouter `/models` request with NO `Authorization` header, makes NO request to the Scaleway URL, and reports one
      status per provider. `tests/test_cloud_models.py::test_search_catalog_without_key` is UPDATED to assert "no
      request to the Scaleway URL and no Authorization header on any request" (its old `calls == []` cannot hold), and
      `_client` routes the fake by URL: the OpenRouter fake serves ONE priced record (`vendor/live-x`), which must appear in
      `items` with `live: true`; exactly one request reaches the OpenRouter URL and none the Scaleway URL; any URL the
      fake does not route raises `AssertionError` (never a silent 401).
- [x] AC3 With the one-record-per-rule fixture of scenario 1, removing any single rejection rule (price check, each
      `exclude` entry, endpoint check, output-modality check, `_ID`) makes exactly one record reappear and the test
      fail; the kept records are the priced text chat model and the image-input model; a record (k) priced `"n/a"` and
      a record (l) priced `"1e400"` are dropped alone, the rest still parse; `/api/cloud/add` answers 400 for every
      rejected id and for `-x/y` and `--config=a`.
- [x] AC4 The stored snapshot of an added live-only model equals the server's cached record for that id; `CloudIn` has
      exactly the fields `{provider, id}` with no defaults (a body without `provider` → 422); `data/cloud-models.json`
      never contains the key; malformed snapshot fields are dropped on load; an entry without snapshot still loads with
      `price_unknown: true`; `model_labels()` returns the snapshot label; a POST to `/api/cloud/add` carrying extra
      `label`/`in_usd` fields stores the CACHED label and price, not the posted ones; the 503 case's fake raises
      `httpx.ConnectError`; a live label containing `\u202e` and a zero-width space is stored without them.
- [x] AC5 Direct run against a fake stream whose final chunk has `usage.cost = 0.0123` stores `runs.cost_usd =
      0.0123`; `cost: 0` stores 0.0; without `usage.cost`, or with `cost: "0.01"`, `cost: -1` or `cost: true`, it stores
      tokens × catalog price.
- [x] AC6 Harness run through the proxy against a fake upstream: two calls, only the first reports `cost` (0.01), the
      second reports tokens only → stored cost = 0.01 + tokens × price of the second; the upstream bodies received by
      the fake contain `provider: {data_collection: "deny"}` and the REAL id (`openai/gpt-oss-120b`), while the harness
      config files contain the alias (`openai_gpt-oss-120b`), seen through `fake_agent.py`'s `seen-config.txt` copy; a
      harness body carrying `provider: {data_collection: "allow", order: ["X"]}`, `models: ["a/b"]` and
      `plugins: [{id: "web"}]` reaches the upstream with exactly `provider: {data_collection: "deny"}` and none of the
      other keys.
- [x] AC7 A direct body for an OpenRouter model contains `provider: {data_collection: "deny"}`; an entry with
      `extra_body: {provider: {order: [x]}}` sends `provider: {data_collection: "deny", order: [x]}` (deep merge);
      `test_openrouter_entries_deny` asserts every OpenRouter entry's effective `extra_body` in the REAL catalog
      contains `data_collection: "deny"`; for a Scaleway catalog
      model, the body `run_direct` builds equals a dict recorded from `main` for the same model, prompt and seed
      (literal in the test, recorded on `main` before Phase 1, for `mistral-medium-3.5-128b` AND `glm-5.3`, with the model
      dict built by `cloud.to_model` from the real catalog entries); after `to_model(entry_with_order)`,
      `to_model(plain_entry)["extra_body"] == {"provider": {"data_collection": "deny"}}` (no shared-dict mutation); a
      Scaleway-shaped upstream behind the proxy receives a body with no `provider` key.
- [x] AC8 Two fixtures, one with only a top-level `error` object, one with only `finish_reason: "error"`, each with
      `usage: {prompt_tokens: 10, completion_tokens: 3, cost: 0.002}` in the stream, make `run_direct` raise
      `upstream error: …` with exactly that `e.usage`, and `judge.call_api` raise `JudgeError`.
- [x] AC9 `GET /proxy/{run}/v1/models` for a run whose model has an alias lists the alias.
- [x] AC9b Rendering every harness of `config/harnesses.yaml` (command, `files:`, `env:`, judge variant) with an
      OpenRouter model, through the single mapping function `run_cli` calls (`harness_mapping(model, base_url, workdir,
      prompt)`), gives per harness a number of alias occurrences equal to its number of `{model}` placeholders (≥ 1
      across command, files and env) and never the raw `vendor/model` id; an Ollama `hf.co/…` model and a Scaleway model
      render unchanged.
- [x] AC9c The harness warning in `app/static/js/ui/router.js` contains the CLO sentence; `i18n-fr.js` has the new full
      text and no longer has the old one.
- [x] AC9d Proxy outcomes (fake upstream + `fake_agent.py`, which prints every HTTP error body it receives):
      (i) last chat call gets HTTP 402 whose body contains `BALANCE-MARKER-123` → run fails with the fixed "no
      OpenRouter credits left" text, and neither `runs.error` nor `runs.response` contains `BALANCE-MARKER-123`;
      (ii) last chat call streams an error chunk, then the harness's last request is `GET models` (200) → error;
      (iii) every chat call succeeds, then a trailing `GET models/<alias>` returns 404 → success;
      (iv) an early chat call fails with an error chunk, a later one succeeds and the harness exits right after `[DONE]`
      → success; (iv-b) a mid-stream error chunk with `error.code` 402 and `BALANCE-MARKER-123` in its message → the
      harness receives the fixed text, the marker appears in neither `runs.error` nor `runs.response`;
      (v) last chat call returns HTTP 500 (not 401/402, no error chunk) and the harness wrote its deliverable
      → success, as today; (vi) a Responses stream ending in `response.failed` → error, with the message asserted;
      (vii) positive control: the same fixture as (i) with HTTP 500 and the marker → the marker DOES appear in
      `runs.error` (proves the printing path, so its absence in (i)/(iv-b) means something). Cases (ii), (iii), (v)
      assert message text / `status == "success"` and `error is None`. The outcome-shape table (Chat error-only,
      finish-reason-only, Responses `status: failed`, `type: error`, `response.failed`, normal terminal → ok,
      `response.incomplete` → ok, `GET models` → nothing) runs in-process against the proxy router.
- [x] AC9e Direct run: HTTP 401 → "OpenRouter refused the API key (HTTP 401): check OPENROUTER_API_KEY in .env, then
      restart the app", HTTP 402 → the fixed credits text, both with a marker in the fake body that must be absent; HTTP 500
      with JSON `error.message` → `HTTP 500 : <message>`; HTTP 500 with a non-JSON body → unchanged `HTTP 500 : <body>`;
      a 403 body with `metadata.flagged_input: "FLAG-MARKER"` and `metadata.raw: "RAW-MARKER"` leaves neither marker in
      `runs.error`, `runs.response` or the body the harness receives (direct and proxy paths).
- [x] AC9g Secrets: with `OPENROUTER_API_KEY=sk-or-v1-TESTMARKER…` and `SCW_SECRET_KEY=scw-TESTMARKER` set,
      `fake_agent.py`'s dump of its own environment contains neither marker; a fake agent that prints the key value
      yields a `runs.error`/`runs.response` and a `_share_payload` without it (`[redacted key]`);
      `POST /proxy/<run>/v1/completions` and `GET /proxy/<run>/v1/key` return 404 and the fake upstream receives
      nothing; a 302 from the fake upstream is not followed.
- [x] AC9f `/api/catalog` reports `hidden_cloud` for an added OpenRouter model when the key is unset; `/api/cloud/add`
      answers 503 for a live-only id when the live list is unreachable.
- [x] AC10 With the model built by `load_models` from a `cloud-models.json` snapshot: `max_output = 8192` → `max_tokens`
      8192 (provider default 16384); `max_output = 65536` → 16384; the proxy caps a harness request of 32000 at 8192.
- [x] AC11 `/api/usage`: an OpenRouter model's row has `provider == "OpenRouter"`, a Scaleway row `"Scaleway"`, an
      unknown paid id `None`; `eur_to_usd` is still returned (1.15) and `tests/test_usage.py:46` still passes.
- [x] AC12 Leaderboard (`tests/test_leaderboard.py`, every fixture run with `vram_mb`/`ram_model_mb` None as in its
      `run()` helper): `vendor/model-x:tee` (in the test catalog) → `local: false`, `provider == "OpenRouter"`; a
      Scaleway id → `provider == "Scaleway"`; `qwen3.5:9b` and `hf.co/x/y:Q4` → `local: true`; `huihui_ai/x:8b` →
      `local: true`; `x/y:thinking` → `local: false`; `x/y:thinking` WITH VRAM data → `local: true`; `x/y:thinking` listed as an
      `api: ollama` model of the test's model set → `local: true`. AC11 and AC12 monkeypatch `cloud.provider_labels` and
      the set of Ollama ids, set `DISCOVER_OLLAMA_MODELS=0`, and never read `settings.config_dir` (order-independent).
- [x] AC13 On the unmodified tree, `test_catalog_ids_unique` and `test_duplicate_id_dropped` pass; applying each of
      Guard 1 mutation rows 1-4 to a scratch copy makes the named test fail; H1 makes `test_duplicate_id_dropped` fail.
- [x] AC14 (a) `grep -n Scaleway app/static/pages/new-run.html app/static/js/pages/new-run.js
      app/static/pages/usage.html app/static/js/pages/usage.js` prints only: the `#judge-help` text, the New campaign
      intro sentence, the Usage costs-note sentence ("…Scaleway costs are estimated…"), and `//` or `/* */` comments; (b) `grep -nE 'T\("[^"]*Scaleway'
      app/static/js/pages/new-run.js app/static/js/pages/usage.js` prints nothing; (c) every new English `T()`/HTML
      string has an `i18n-fr.js` entry and `tests/test_i18n.py` + `tests/test_design_rules.py` pass.
- [x] AC15 `./test.sh` passes (CI's `test` check on the pushed head); when Docker is available,
      `docker run --rm --network none soleur-bench-tests` also passes (loopback still serves the uvicorn fakes, so a
      real network call fails the suite; the image has no `git`).
- [x] AC16 `grep -c 'a routing preference, not a guarantee' README.md` = 1; `grep -c '^OPENROUTER_API_KEY=' .env.example`
      = 1 and `grep -c '^OPENROUTER_BASE_URL=' .env.example` = 1; `awk '/^## 5\./{f=1;next} /^## /{f=0} f'
      docs/DATA_SCIENCE.md | grep -c 'usage.cost'` ≥ 1.
- [x] AC17 `git diff --name-only origin/main...HEAD` lists only the files of `## Files to Edit` and `## Files to
      Create`, this plan, `knowledge-base/project/specs/feat-one-shot-openrouter-provider/{decision-challenges.md,
      session-state.md,tasks.md}`, and `knowledge-base/product/design/new-campaign/cloud-providers.pen` with its 5
      `screenshots/*.png` — nothing under `.soleur/`, no `.env`, nothing under `data/`.

## Test Scenarios

### Research Insights (test design, deepen pass)

- **Network guard:** `tests/test_openrouter.py` has an autouse fixture that monkeypatches `socket.create_connection`
  to refuse any host other than 127.0.0.1, so a `live_models` refactor to `httpx.Client` cannot silently reach
  openrouter.ai on a dev machine. It imports `app.api.*`, `app.state` and `app.main` only inside test functions (the
  guard at `tests/test_e2e.py:117` fails otherwise).
- **Layering:** proxy scenarios (7, 8b, AC9, AC10's proxy half, the outcome-shape table, 401/402/403 rebuilding, path
  allowlist, `strip_body`) run in-process: `monkeypatch.setattr(app.proxy.httpx, "AsyncClient", ...)` with an
  `httpx.MockTransport` that records bodies, driven by `TestClient(FastAPI().include_router(make_router(col, 10)))`,
  the pattern of `tests/test_e2e.py:801-841` with a literal upstream model dict. Harness cases (AC9d ii-vi, AC6, AC9g)
  call `runner.run_cli` directly against a module-scoped uvicorn serving the proxy and the fake upstream; only three
  cases stay at campaign level. Estimated added runtime +2 to 4 s (vs +5 to 15 s all at campaign level; not measured).
- **The "recorded before yield" property (AC9d iv)** is verified by an in-process test that reads the collector right
  after the generator yields the terminal frame, not by a subprocess race.
- **The e2e `models.yaml`** (`tests/test_e2e.py:136-140`, exact-set assertion at `:162`) is not extended; OpenRouter
  models in harness tests come from a separate config dir.
- **AC13 mutation rows** run on a scratch copy pointed to by `CONFIG_DIR`, never on the tracked YAML; AC16/AC17 are
  reviewer commands, never pytest (the CI image has no git).

All network calls are faked (`httpx.MockTransport` as in `tests/test_run_direct.py`, a URL-routed monkeypatched
`cloud.httpx.get` as in `tests/test_cloud_models.py:49-68`, the uvicorn fake upstream of `tests/test_judge.py:27-66`
/ `tests/test_e2e.py:78-135` for proxy paths). Env vars via `monkeypatch`; `AUTO_SHARE=0` from `tests/conftest.py`.

1. Live-list parsing, one record per rejection rule, each failing ONLY that rule (otherwise priced ≥ 0, chat endpoint,
   text output, valid id): (a) `nvidia/router-x` priced `-1`; (b) `openrouter/fusion` priced `0.000001`;
   (c) `vendor/m:free`; (d) `vendor/m:batch` WITH the chat endpoint; (e) `vendor/m:online`; (f) `vendor/m-noch` with no
   chat endpoint; (g) `vendor/img` with `output_modalities: ["image"]`; (h) `~vendor/m-latest`. Kept: (i) a priced text
   chat model (prices × 1e6, `max_output` parsed) and (j) an image-input model (`images: true`; (i) has `images: false`).
2. Public list without key → no `Authorization` header; with key → header present.
3. Add snapshot from cache; body without `provider` → 422; key absent from JSON; malformed snapshot field dropped; 503
   when the list is unreachable.
4. `to_model` caps `max_tokens` by `max_output`; entry `extra_body` deep-merges over the provider's at `provider`;
   every OpenRouter entry of the real catalog keeps `data_collection: "deny"`.
5. `run_direct`: OpenRouter `extra_body` in body; `usage.cost` captured; Scaleway body equals the recorded dict.
6. `run_direct` / `call_api`: error chunk after content → failure with usage; 401 → fixed text.
7. Proxy (fake upstream): `extra_body` merged, real id upstream, per-call cost with one call lacking `cost`, alias in
   `/models`, 401/402 body replaced on streaming and non-streaming paths.
8. Harness via `fake_agent.py` with an OpenRouter-shaped id: alias written in config files, run succeeds; template
   render test over every harness (AC9b); AC9d cases (i)-(vi).
8b. Proxy streaming: upstream sends usage with `cost` only in the final chunk (the proxy forces `include_usage`,
   OpenRouter always sends usage) → cost summed.
9. `campaigns.run_cost` (in `tests/test_e2e.py`): measured wins; None → estimate; failure path sums `cost` across
   attempts.
10. Usage provider per model (`tests/test_usage.py`) + leaderboard `local` cases of AC12 (`tests/test_leaderboard.py`).
11. Guard 1 rows + harness rows (`test_catalog_ids_unique`, `test_duplicate_id_dropped`,
    `test_usage_reads_catalog_through_providers`).
12. Existing suites: `tests/test_cloud_models.py` (updated as in AC2/AC4), `tests/test_judge.py` (`SCW_SECRET_KEY`
    messages unchanged), `tests/test_usage.py` (unchanged assertions pass).

## Success Metrics

- A teammate with only `OPENROUTER_API_KEY` set can add a model in search and complete a direct + OpenCode campaign
  with costs visible in the Usage tab.
- Usage-tab OpenRouter totals match the OpenRouter activity page within rounding (measured cost).

## Dependencies & Risks

- OpenRouter account + credits (operator; no code dependency, tests are offline).
- The Codex harness uses the Responses API (`config/harnesses.yaml:139`), OpenRouter's OpenAI-compatible, stateless `/api/v1/responses` endpoint: failure events
  are detected (AC9d vi), but a live Codex + OpenRouter run is unverified (README says so).
- `data_collection: deny` reduces the upstream pool for some models → same visible failure mode.
- Mixed upstreams under one id (documented limit).
- Harness that validates its model with a call other than `GET /models` (not observed) would fail visibly.
- Spend: frontier models in live search cost 10-50x Scaleway; prepaid credits running out gives HTTP 402 failures
  mid-campaign (visible). A pre-launch cost estimate is deferred (decision-challenges row "Pre-launch cost estimate").

## Sharp Edges

- A plan whose `## User-Brand Impact` section is empty, contains only `TBD`/`TODO`/placeholder text, or omits the
  threshold will fail `deepen-plan` Phase 4.6. Fill it before requesting deepen-plan or `soleur:work`.
- `cloud.providers(...)[0]` must stay Scaleway (`tests/test_cloud_models.py:114` reads it); `new-run.js:205`
  (`r.providers[0]`) is replaced by one status line per provider. Append OpenRouter.
- The catalog key `provider` inside `extra_body` is OpenRouter's routing object; the model dict's `provider` field is
  the app's provider LABEL. Never merge the model dict into a request body.
- `T()` output must never be compared or sent to the server: provider ids sent to `/api/cloud/add` come from
  `data-cp` (raw id), not from a translated label.

## References & Research

- OpenRouter docs pages listed in `### External documentation`.
- CTO rulings: `knowledge-base/project/specs/feat-one-shot-openrouter-provider/decision-challenges.md`.
