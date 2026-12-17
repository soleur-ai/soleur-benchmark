"""Strengths and weaknesses of each model, computed from the AI judge grades of the whole team.

A plain mean per department hides what matters (a landing page can look great and still be full of wrong facts), so
two axes are measured: the **domain** of the task (engineering, finance...) and the **skill**, one of the criteria the
judge scores on every answer (factual accuracy, instruction following...).

The measure is relative: a hard task pulls every model down, so each score is compared with the mean score of the
OTHER models on the same task and the same criterion (a fixed effect per task x criterion, like a linear regression
with one coefficient per cell, leave-one-out). That gap (`gap`) ranks the models for one category (the filter).
The unit is the answer, not the criterion score: the scores of one answer are correlated, counting them separately
would make the result look surer than it is.

The tags show the profile of a model, so they use the gap RELATIVE to its own level (`rel` = category gap minus the
mean gap of the model over everything it did). Without that, the best model is green everywhere and the weakest red
everywhere, and no tag says what a model does better or worse than usual.

The overall score ranks the models. A model graded on 2 departments out of 8 must not beat one graded on all of
them, so the overall gap is (1) averaged with the same weight per department, so a model tested a lot in one
department is not judged on that one, then (2) shrunk toward 0 (the mean of the models) by n / (n + SHRINK_PROMPTS),
n = distinct prompts graded: the fewer prompts, the closer to average (empirical-Bayes shrinkage, as in a ridge
regression). The score is the mean grade of everybody + that adjusted gap, out of 5.

A tag needs a relative gap of at least MIN_GAP points, on at least MIN_RUNS answers, and a gap clearly above the noise
(t >= MIN_T). Otherwise the category stays "not enough data": no tag is better than a wrong one.
"""
from __future__ import annotations

import statistics as st
from collections import defaultdict

MIN_GAP = 0.4   # points (out of 5) above / below the other models
MIN_RUNS = 3    # answers behind a tag
MIN_T = 1.5     # gap / standard error
MAX_TAGS = 3    # shown on a leaderboard card
SHRINK_PROMPTS = 6  # prompts at which half of a model's measured gap is believed (about one department)


def _cell_stats(runs: list[dict]) -> dict:
    """{(prompt, criterion): {config: [scores]}} for every numeric score of the runs."""
    cells: dict[tuple, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for r in runs:
        for cid, sc in ((r.get("judge") or {}).get("scores") or {}).items():
            if isinstance(sc, (int, float)):
                cells[(r["prompt_id"], cid)][r["config"]].append(sc)
    return cells


def _gap(values: list[float], level: float) -> dict | None:
    """values: gaps vs the other models (one per answer). level: mean gap of the model over everything it did."""
    n = len(values)
    if not n:
        return None
    rel = [v - level for v in values]
    mean = st.fmean(rel)
    se = (st.stdev(rel) / n ** 0.5) if n > 1 else None
    t = None if se is None else (mean / se if se > 1e-9 else (99.0 if mean > 0 else -99.0 if mean < 0 else 0.0))
    return {"gap": round(st.fmean(values), 2), "rel": round(mean, 2), "n": n, "t": None if t is None else round(max(-99.0, min(99.0, t)), 1)}


def _kind(g: dict | None) -> str | None:
    if not g or g["n"] < MIN_RUNS or g["t"] is None or abs(g["rel"]) < MIN_GAP or abs(g["t"]) < MIN_T:
        return None
    return "strength" if g["rel"] > 0 else "weakness"


def _need(domain_sizes: dict | None, d: str) -> int:
    """Graded answers needed for a department to count as evaluated: MIN_RUNS, but never more than the number of
    prompts of that department (a department with 2 prompts must not need 3 answers, or a model that did every
    prompt once would stay "not evaluated" there for ever)."""
    size = (domain_sizes or {}).get(d)
    return max(1, min(MIN_RUNS, size)) if size else MIN_RUNS


def compute(runs: list[dict], domains: list[str], skills: list[dict], domain_sizes: dict | None = None) -> dict:
    """runs: successful answers with `config` (model|harness, every PC pooled), `domain`, `prompt_id` and
    `judge.scores` ({criterion id: score}). skills: the common criteria [{id, label}]. domain_sizes: {department:
    number of prompts of the benchmark in it}, to lower the answers needed in a small department (see `_need`).
    Returns {config: {"domains": {d: gap}, "skills": {id: gap}, "tags": [...], "score", "answers", "prompts",
    "missing": [{id, n}]}} where gap = {gap, rel, n, t, kind}."""
    skill_ids = {s["id"] for s in skills}
    cells = _cell_stats(runs)
    dom_vals: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    skill_vals: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    level: dict[str, list[float]] = defaultdict(list)  # gap of each answer vs the others: the model's own level
    for r in runs:
        deltas = []
        for cid, sc in ((r.get("judge") or {}).get("scores") or {}).items():
            if not isinstance(sc, (int, float)):
                continue
            others = [x for c, xs in cells[(r["prompt_id"], cid)].items() if c != r["config"] for x in xs]
            if not others:
                continue  # nobody else did this task: nothing to compare with
            d = sc - st.fmean(others)
            deltas.append(d)
            if cid in skill_ids:
                skill_vals[r["config"]][cid].append(d)
        if deltas:  # one value per answer for the domain
            dom_vals[r["config"]][r["domain"]].append(st.fmean(deltas))
            level[r["config"]].append(st.fmean(deltas))
    out: dict[str, dict] = {}
    all_scores = [x for r in runs for x in ((r.get("judge") or {}).get("scores") or {}).values()
                  if isinstance(x, (int, float))]
    grand = st.fmean(all_scores) if all_scores else 0.0
    labels = {s["id"]: s.get("label", s["id"]) for s in skills}
    for config in {r["config"] for r in runs}:
        lv = st.fmean(level[config]) if level[config] else 0.0
        mine = [r for r in runs if r["config"] == config]
        prompts = len({r["prompt_id"] for r in mine})
        per_dom = [st.fmean(v) for v in dom_vals[config].values() if v]
        balanced = st.fmean(per_dom) if per_dom else 0.0
        adjusted = balanced * prompts / (prompts + SHRINK_PROMPTS)
        res = {"domains": {}, "skills": {}, "tags": [], "level": round(lv, 2), "answers": len(mine), "prompts": prompts,
               "score": round(max(1.0, min(5.0, grand + adjusted)), 2), "adjusted_gap": round(adjusted, 2)}
        for axis, ids, vals in (("domains", domains, dom_vals), ("skills", [s["id"] for s in skills], skill_vals)):
            for i in ids:
                g = _gap(vals[config].get(i, []), lv)
                if g:
                    need = _need(domain_sizes, i) if axis == "domains" else MIN_RUNS
                    res[axis][i] = {**g, "kind": _kind(g), "ok": g["n"] >= need}
        cand = [{"axis": a[:-1], "id": i, "label": labels.get(i, i), **g}
                for a in ("domains", "skills") for i, g in res[a].items() if g["kind"]]
        cand.sort(key=lambda x: -abs(x["rel"]))
        res["tags"] = cand[:MAX_TAGS]
        res["candidates"] = cand  # every tag that passed the guards: the AI judge may only pick among them
        # Domains with no (or too few) graded answers: the model is "not evaluated" there, whatever its score.
        res["missing"] = [{"id": d, "n": res["domains"].get(d, {}).get("n", 0)} for d in domains
                          if res["domains"].get(d, {}).get("n", 0) < _need(domain_sizes, d)]
        out[config] = res
    return out
