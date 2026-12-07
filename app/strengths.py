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


def compute(runs: list[dict], domains: list[str], skills: list[dict]) -> dict:
    """runs: successful answers with `config` (model|harness, every PC pooled), `domain`, `prompt_id` and
    `judge.scores` ({criterion id: score}). skills: the common criteria [{id, label}].
    Returns {config: {"domains": {d: gap}, "skills": {id: gap}, "tags": [...]}} where gap = {gap, n, t, kind}."""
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
    labels = {s["id"]: s.get("label", s["id"]) for s in skills}
    for config in {r["config"] for r in runs}:
        lv = st.fmean(level[config]) if level[config] else 0.0
        res = {"domains": {}, "skills": {}, "tags": [], "level": round(lv, 2)}
        for axis, ids, vals in (("domains", domains, dom_vals), ("skills", [s["id"] for s in skills], skill_vals)):
            for i in ids:
                g = _gap(vals[config].get(i, []), lv)
                if g:
                    res[axis][i] = {**g, "kind": _kind(g)}
        cand = [{"axis": a[:-1], "id": i, "label": labels.get(i, i), **g}
                for a in ("domains", "skills") for i, g in res[a].items() if g["kind"]]
        cand.sort(key=lambda x: -abs(x["rel"]))
        res["tags"] = cand[:MAX_TAGS]
        out[config] = res
    return out
