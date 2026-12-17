---
title: "OpenRouter as a second paid provider: measured cost, key hygiene, provider identity"
date: 2026-12-18
category: integration-issues
module: app/runner.py, app/proxy.py, app/cloud.py, app/judge.py, app/api/usage.py
tags: [openrouter, cost, byok, secrets, review, fix-round]
pr: 39
---

# Learning: OpenRouter as a second paid provider

## Problem

PR #39 added OpenRouter beside Scaleway. A 12-seat review panel and one fix round found that most defects came
from five patterns:

1. **Cost read from a vendor field whose meaning depends on scope.** The first BYOK fix always added
   `usage.cost_details.upstream_inference_cost` to `usage.cost`. OpenRouter's docs say that field is "0 or null"
   without BYOK, but only in the `/generation` section. Their own SDK example shows `upstreamInferenceCost` equal to
   `cost` on an `isByok: false` call, so adding it would have doubled every non-BYOK bill. That bill shows on the
   leaderboard, on the Usage tab and in the public `resultats` files.
2. **Keys redacted after cutting a text.** If a text is cut to N characters first, a key that sits across the cut
   escapes the full-key match. This happened in judge issues, judge errors and harness output.
3. **A provider identified by its display label.** The server rebuilt `provider_id` from the label, and the JS
   compared `"OpenRouter"` as a string. Two providers with the same label merged their costs.
4. **An `extra_body` field could override the forced request fields.** On the proxy path the catalog `extra_body`
   was merged after `model` and `stream_options`, so it could change the model that answers or turn off the usage
   report the cost is read from.
5. **A size cap checked after the full download.** `len(r.content) > cap` runs once `httpx.get` has already read
   the whole body into memory.

## Solution

- `measured_cost` adds the upstream charge only when `usage.is_byok is True`. A test uses OpenRouter's own non-BYOK
  example: the cost must not double.
- `runner.redact_cut(text, limit)` removes control characters, redacts keys on the whole text, then cuts. The judge
  and runner cut sites call it, so there is one way to shorten a text that may hold a key.
- `cloud.provider_map(s, provs)` returns `model -> (provider id, label)`, with the id taken from the provider. A
  `models.yaml` label maps to an id only when exactly one provider has that label. `by_provider` is keyed by
  `(id, label)`. The page tests `provider_id`.
- `_extra_body` drops the reserved keys (`model`, `models`, `messages`, `input`, `stream`, `stream_options`). The
  proxy and `run_direct` set those fields after the merge. A malformed provider `extra_body` is replaced by
  `data_collection: deny` (fail closed). `config/models.yaml` entries are not filtered yet (#48).
- `_fetch_list` streams the body: it checks Content-Length, counts bytes as they arrive, and applies a deadline to
  the whole download.
- Retry accounting (CTO ruling A): a run's cost includes billed failed attempts. Its tokens stay those of the
  answer, because the length and speed statistics read them. "Re-run the failed runs" keeps the spend that earlier
  attempts recorded.

## Key Insight

When a vendor doc quote decides a money calculation, record **which section and endpoint** the quote comes from, and
test against the vendor's own example payload rather than a value made up for the test. A note scoped to one
endpoint, read as universal, passed a 12-seat panel. It was caught only because a fix-round seat re-read the page.

The same habit applies to the PR's own text: a commit message or docstring that says "never" or "every" is a claim
about every call path. Grep every consumer before writing it. The verification seat found that "extra_body never
sets the model" covered catalog models only.

## Session Errors

1. **Context7 quota ran out during planning.** Recovery: read the vendor docs directly. **Prevention:** cite the doc
   URL and its section in the plan, so the next reader can check the scope.
2. **Both CTO rounds were used in planning, and one row was left pending.** Recovery: applied the stricter default.
   **Prevention:** batch every technical row into the first CTO spawn.
3. **The claim "the key never reaches a harness" was false on main** (`run_cli` passed `**os.environ`). Recovery:
   added `runner.child_env()` and AC9g. **Prevention:** run the command that would disprove a security claim before
   writing it into a plan.
4. **The guard-contract lint was missing the "Mutation matrix" label.** Recovery: added the label.
   **Prevention:** run the plan linter before the deepen pass returns.
5. **`test_e2e` leaked `CONFIG_DIR`, and tests importing `app.api.*` depend on import order.** Recovery: a fixture
   pins the folder, and those test files sort after `test_e2e.py`. **Prevention:** tests that read the real config
   pin `settings` explicitly with `replace(get_settings(), config_dir=ROOT / "config")`.
6. **The format-lint gate reported MISSING** (this repo has no formatter). Recovery: the CTO exempted it, tracked in
   #47. **Prevention:** adopt ruff (#47).
7. **The completion floor tripped on the untracked `.soleur/` folder.** Recovery: listed it in `info/exclude`.
   **Prevention:** exclude `.soleur/` at worktree creation.
8. **Pushing over SSH failed.** Recovery: HTTPS with the `gh` credential helper (GIT_CONFIG_* variables).
   **Prevention:** check the push transport at the start of the session.
9. **The first retry fix summed the failed attempts' tokens.** Recovery: cost only. A seat then flagged the token
   gap, and the CTO ruled option A, now documented. **Prevention:** before changing a stored column, list who reads
   it (`app/stats.py` METRICS, compare medians).
10. **The BYOK doc note was scoped to one endpoint and read as universal** (see Problem 1). Recovery: added the
    `is_byok` gate and a test built from the vendor's example. **Prevention:** see Key Insight.
11. **`seat-guard-preflight.sh` was run without `--loaded-root`** and reported the guard INACTIVE. Recovery: reran
    with the plugin root. **Prevention:** always pass `--loaded-root <plugin root>`.
12. **A new catalog test reached the network (`host.docker.internal`) and read the e2e config.** Recovery: pinned
    `settings` and stubbed `is_installed` and `size_info`. **Prevention:** a route-level test stubs every Ollama
    lookup the route makes.
13. **An existing test asserted fail-open behavior** (a malformed provider `extra_body` dropped the deny).
    Recovery: the test now asserts fail-closed. **Prevention:** when a fix makes a check stricter, look for
    tests written against the old, weaker behavior.
14. **The live-list tests faked `httpx.get`**, so streaming the list broke them. Recovery: the autouse fixture in
    `tests/conftest.py` sends `httpx.stream` to the patched `get`. **Prevention:** fake the transport
    (`httpx.MockTransport`) rather than a module function.
15. **Commit 4eb0a15 says "extra_body never sets …", but the filter covers catalog models only.** Recovery: filed
    in #48. **Prevention:** grep every consumer of a field before writing "never" or "every" about it.
16. **A foreground test run went past the 120 s default** and was moved to the background. Recovery: waited for it.
    **Prevention:** pass `timeout` on full-suite runs.

## Tags
category: integration-issues
module: cloud providers (OpenRouter)
