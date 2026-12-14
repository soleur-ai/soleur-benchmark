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
A department with fewer than `MIN_RUNS` graded answers is listed as *not evaluated*, whatever the score. A model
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
  heatmaps show the gaps vs the other models; a cell with fewer than `MIN_RUNS` graded answers is `n/e` (not evaluated).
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

### Yes/no criteria scored by the app (SAE-62)
- **Question:** a criterion that is a plain fact (the totals of a table, an amount, a date) should not depend on the
  mood of a model.
- **Method:** in `prompts/evaluation.yaml`, a criterion with `auto: [checks]` is removed from the list sent to the
  judge and scored by the app (`judge.auto_scores`, with the checks of `app/checks.py`). All checks pass = **5**, any
  fails = **1** (no middle score: it is a yes/no), and each failed check is added to the issues ("checked by the
  app"). Their scores join the judge's in the grade (`auto: true`), and the verdict is computed on all of them.
- **Limits:** a check finds a value in the text, not where it sits: a right number in a wrong cell passes. Rounding
  is written in the pattern (`7[.,](7|69|70)`). Only five criteria use it so far (sales-stats, sales-invoice).
  Criteria of a prompt judged in a harness (the judge recomputes with a script) were left to the judge.

### Severity of the criteria (SAE-63)
- **Question:** a wrong figure and an awkward sentence should not weigh the same.
- **Method:** each criterion of `prompts/evaluation.yaml` is **critical**, **major** (default) or **minor**. The
  judge is not told (it would bias its scores); the app applies it:
  * *verdict* (`judge.verdict_of`): fail = a score <= 2 on a critical or major criterion; pass = every critical and
    major score >= 4 and every minor one >= 3; otherwise partial. A minor criterion never fails an answer.
  * *score of an answer* (`judge.grade_score`): mean of the criterion scores weighted 3 / 2 / 1.
  * *adjusted score and tags* (`strengths.compute`): the gaps of one answer are averaged with the same weights.
- **Limits:** the weights 3 / 2 / 1 are a choice, not measured. The severities were set by hand (critical = facts,
  figures, legal accuracy, safety, broken deliverable; minor = tone, style, polish): the team should review them in the
  Criteria tab. Grades made before this change have no severity stored: their verdict and answer score stay as
  they were (every criterion counts as major), but the adjusted score and tags read the severity from the current file.

## Ideas to develop
- Fit the fixed effects by alternating least squares or a mixed model (`statsmodels`) instead of leave-one-out.
- Fit `SHRINK_PROMPTS` from the data (variance between models vs variance within a model).
- Confidence intervals on the score, shown as an error bar.
- Correlation between the judge score and the automatic checks (`passed`): does the judge say the same thing?
- Agreement between two judges (GLM vs DeepSeek) on the same answers.
