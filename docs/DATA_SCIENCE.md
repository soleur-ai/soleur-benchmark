# Data science in Soleur Bench

Every calculation that turns judge grades and measures into a figure, a rank or a tag is described here: **what
question it answers, the method, its limits, where the code and the test are**. Read this before changing one, and
**add a section when you add a calculation** (same format), so we can develop this part and talk about it.

Data: the AI judge grades (`judgments`: a score 1-5 per criterion and per answer) of **every PC of the team** (the
shared files of the `resultats` branch), plus this PC's own. Never only the local PC.

---

## 1. Strengths and weaknesses of a model (tags on the Overview)

- **Question:** what is a model good or bad at? A plain mean per department hides it (a landing page can be nicely
  written and still full of wrong facts).
- **Code:** `app/strengths.py` (`compute`), route `GET /api/strengths` in `app/api/compare.py`, display in
  `app/static/js/pages/overview.js`. **Tests:** `tests/test_strengths.py`.
- **Two axes:** the *domain* of the task (engineering, finance…) and the *skill*, one of the 4 common criteria the
  judge scores on every answer (instruction following, factual accuracy, language quality, usability).

### 1.1 Gap against the other models (task difficulty removed)
A hard task pulls every model down. Each score is compared with the mean score of the **other** models on the same
cell (same prompt, same criterion): `gap = score − mean(others on that cell)`. This is a linear model with one
coefficient (fixed effect) per prompt × criterion cell, estimated leave-one-out. The gap of a category is the mean of
the gaps of the answers in it. It ranks the models in the **"Best for" filter**.

### 1.2 Unit = the answer, not the criterion score
The scores of one answer are correlated (a good answer is good on every criterion). Counting them separately would
make results look surer than they are. For a domain, each answer counts once (mean of its criterion gaps).

### 1.3 Relative gap (what the tags show)
Against the others, the best model would be green everywhere and the weakest red everywhere. A tag therefore uses
`rel = category gap − the model's own mean gap` (its profile: what it does better or worse than usual). The tooltip
shows both numbers.

### 1.4 Noise guard
A tag needs at least `MIN_RUNS = 3` answers, `|rel| ≥ MIN_GAP = 0.4` point and `|t| ≥ MIN_T = 1.5`
(`t = mean / standard error` of the per-answer values). Otherwise no tag: a missing tag is better than a wrong one.
At most `MAX_TAGS = 3` tags per card, the largest `|rel|` first.

### 1.5 "Not evaluated" (blue tag)
A department with fewer than `MIN_RUNS` graded answers (or fewer than its number of prompts, if it has less than `MIN_RUNS`, e.g. finance and product with 2 prompts) is listed as *not evaluated*, whatever the score. A model
graded on 2 departments out of 8 shows `Not evaluated: 6/8 domains`.

## 2. Overall score of the leaderboard

- **Question:** how to rank models that were not tested on the same things?
- **Method:** (1) the overall gap is the mean of the department gaps, **same weight per department**, so a department
  tested a lot does not dominate; (2) it is **shrunk toward 0** (the mean of the models) by `n / (n + 6)`, with `n` =
  distinct prompts graded (`SHRINK_PROMPTS`). Empirical-Bayes shrinkage, the same idea as a ridge regression: with few
  prompts the estimate is pulled to the average, so a model graded on 5 prompts cannot top one graded on 24.
  (3) `score = mean grade of everybody + adjusted gap`, clamped to 1-5.
- **Where it is used:** the Overview and Compare > Leaderboard / Analysis rank on this score. Compare computes it for
  the judge chosen there (`app/api/leaderboard.py` calls `strengths.compute`), the Overview with the latest judge of
  each answer. The raw mean of the prompt scores (and its 95 % margin) stays in the model details. The Analysis
  heatmaps show the gaps vs the other models; a cell below that threshold is `n/e` (not evaluated).
- **Models are pooled across PCs and across harness runs of the same model × harness:** the quality of an answer does
  not depend on the machine (speed does, and is not part of this score).
- **Limits:** `SHRINK_PROMPTS = 6` is a judgement call, not fitted. The judge itself has a bias (one judge per
  campaign, see `config/judge.yaml`): the gaps are relative to the judge used. Few answers per category (3-12 today):
  tags will move when campaigns are added.

## 3. One-line profile written by the AI judge (Overview)

- **Question:** can the leaderboard say in one sentence what a model is good at, without the judge inventing anything?
- **Method:** one judge call per model (button "Profile with the AI judge", paid API, a few hundred tokens). The judge
  never sees answers, only the numbers of sections 1 and 2 (score, gaps, departments not evaluated, every tag that
  passed the guards). It writes one sentence and **picks its tags only among those candidates**; a tag that is not a
  computed candidate is dropped, the sentence is cut at 200 characters (`app/model_summary.py`).
- **Freshness:** the profile is stored with a hash of the statistics it was written from. New grades change the hash:
  the profile is no longer shown (and the button writes it again) instead of describing an old state.
- **Limits:** the sentence is the judge's wording of the numbers, not a new measurement; a judge of the same family as
  the model is refused. The profile stays on this PC (not shared on `resultats` yet).

## 4. Answers inspected by the app before the judge (pages, SQL, scripts, pipeline)

- **Question:** can the judge grade a web page or code without running tools itself, for far fewer tokens?
- **Why:** inside OpenCode the judge needed 7 to 30 steps (browser, audit, SQL, shellcheck...), and every step sends
  the whole conversation again: 55,000 to 750,000 input tokens per grade, 0.17 to 1.75 $ with GLM 5.3 (07/12/2026).
- **Measured (09/12/2026, Llama 3.3 70B campaign, 9 prompts, judge GLM 5.3):** 1.48 $ and about 16 minutes of grading
  in OpenCode; 0.09 $ and about 2 minutes with the reports of the app (2,600 to 5,600 input tokens per grade).
  Prompts concerned: eng-landing, eng-tailwind, mkt-flyer, sales-invoice (pages), eng-sql, ops-deploy-scripts, ops-cicd
  (code, `app/code_inspect.py`). fin-treasury and eng-double-billing stay in OpenCode: their Python must be run.
- **Method:** `prompts/evaluation.yaml` `harness: app`. The app reads the page once (`app/page_inspect.py`, Python
  standard library) and writes a report; the judge gets the page and the report in **one direct call**.
  * Contrast: WCAG 2 ratio `(L1 + 0.05) / (L2 + 0.05)` on the relative luminance of the sRGB colours. Only colours
    written in the CSS (hex, `rgb()`, `white`/`black`, `var(--x)` resolved); a see-through colour is skipped. A pair
    is "sure" only when the same rule sets the text and the background; a text colour alone is compared with the
    page background (`body` / `html` / `:root`, white by default) and listed apart, as "to check".
  * Text size: `rem` and `em` counted at 16 px; `%`, `clamp()` and keywords are not measured.
  * Script: `node --check` (parsed, never run); ids and classes looked up by the script but absent from the page.
  * Tailwind step: share of identical words (`difflib` on the visible text), same headings and landmarks, same script
    (the `tailwind.config` block aside), classes of the old CSS left in the markup and defined nowhere (orphans).
  * Code, never run: SQL in an in-memory SQLite (`checks.run_sqlite`, PostgreSQL syntax converted, ATTACH refused),
    then `PRAGMA foreign_key_check`; shell scripts through `bash -n` (parse only) and shellcheck; the pipeline through
    a YAML parser, the pin of each action (40-character SHA or exact version) and actionlint. A tool that is not
    installed is reported "not checked", never guessed.
  * Printed pages: `@page` size and margins, text under 10 pt, boxes larger than the paper (mm, cm, in, pt, px).
- **Limits:** no rendering. Inherited colours, a background image, the real layout at 390 px and a script that fails
  only at run time are not measured: the judge reads the code for those. "Same rendering" (Tailwind) is judged from
  the code and the report, not from screenshots. Whether a flyer really fits on one page is estimated from the code.
  SQLite is not PostgreSQL: an error may come from a PostgreSQL-only feature (the report says so to the judge).

## 5. Time and cost per answer (Leaderboard, Analysis > By department)
- **Time** = median of `latency_s` (one slow answer does not move it); **cost** = mean of `cost_usd` per answer, in $
  (see the cost source below): what the answer cost, billed failed attempts before it included. By department: the same, on that department's answers only
  (`domain_usage` in `app/api/leaderboard.py`).
- **Price published later:** an answer stores its cost when it is made. A cloud model whose price was unknown then
  stored 0. When `config/cloud-catalog.yaml` now has its price, `_compare_row` (`app/api/compare.py`) recomputes
  that cost from the answer's tokens at read time. The shared files on `resultats` are never rewritten.
- **Cost source, per model call:** OpenRouter reports the cost of each call in `usage.cost` ($); when a call reports
  a real, finite cost between 0 and 1,000 it is used as is (a cost of 0 is valid). Otherwise (Scaleway, Ollama, a
  Responses-API call, a malformed value) the call's cost is its tokens × the model's catalog price: € × `eur_to_usd`
  for Scaleway (`in_eur`/`out_eur`), $ for OpenRouter (`in_usd`/`out_usd`, or the snapshot taken when the model was
  added from the live list). When a call used your own upstream key (`usage.is_byok` true, OpenRouter BYOK),
  `usage.cost` is only OpenRouter's fee, so `usage.cost_details.upstream_inference_cost` is added to it. Without
  BYOK that field is never added: OpenRouter's own example shows it equal to `cost` on such a call. A streamed call the harness cancels before
  the final usage frame reports no tokens and no cost, so it counts as $0 although the provider may bill it.
  A harness run sums its calls (`app/proxy.py`); a direct run has one call
  (`app/runner.py`); a failed run stores the cost of every attempt (`run_cost` in `app/campaigns.py`); a run that succeeds after
  a billed failed attempt adds that attempt's cost, while its tokens stay those of the answer (they feed the length
  and speed statistics), so on such a run the Usage tab's token totals undercount what was billed, while its cost
  is complete. "Re-run the failed runs" keeps what the earlier attempts recorded and adds the new attempts to it
  (`_attempts` in `app/campaigns.py`).
- **Mixed upstreams:** OpenRouter can serve one model id from several upstream providers (quantization and price may
  differ), so two answers of the same id may not come from the same deployment. The catalog only curates models that
  accept `seed`, `max_tokens` and `temperature`; an entry can pin an upstream with `extra_body.provider.order`.
- **Backfill unchanged:** the read-time recomputation above still only fills a stored cost of 0 or empty.
- **Local or cloud (leaderboard):** a model is local when one of its runs has VRAM/RAM data, when it is an `api: ollama`
  model of this PC, when its id starts with `hf.co/`, or when its id has a `:` (Ollama tag) and is unknown to the
  cloud catalogs. A namespaced id such as `user/model:tag` with no VRAM data and unknown to this PC reads as local
  only when its `:` suffix is not shaped like an OpenRouter variant tag: one lowercase word other than `latest`
  (`free`, `beta`, `thinking`, `nitro`… and any future tag; `_CLOUD_VARIANT` in `app/api/leaderboard.py`). An Ollama
  tag such as `q4_K_M` or `7b` (digits, `_`) stays local; a namespaced Ollama model with a one-word tag
  (`user/model:instruct`) reads as cloud in that case (no VRAM data, not an Ollama model of this PC). Each row also names its provider (Scaleway, OpenRouter), so the same model on
  two providers reads as two rows.
- **Limits:** today's price is applied to old answers; local models (Ollama) have no cost; a successful retry's
  failed-attempt tokens are not counted in the token totals, their cost is.

## Ideas to develop
- Fit the fixed effects by alternating least squares or a mixed model (`statsmodels`) instead of leave-one-out.
- Fit `SHRINK_PROMPTS` from the data (variance between models vs variance within a model).
- Confidence intervals on the score, shown as an error bar.
- Correlation between the judge score and the automatic checks (`passed`): does the judge say the same thing?
- Agreement between two judges (GLM vs DeepSeek) on the same answers.
