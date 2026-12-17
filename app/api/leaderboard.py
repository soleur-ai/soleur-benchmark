"""Compare > Leaderboard and Analysis: every model ranked on the AI judge grades, on one common base.

The base is always the same, with no "test conditions" to pick: the answers made with the current benchmark prompts,
on every machine and every context window, from this PC and the team, minus the runs "to redo" (old OpenCode) and
the campaigns archived by hand. A campaign shared several times counts once.

How a score is computed (so that a model tested on many easy prompts does not beat one tested on hard ones):
  1. score of one answer = mean of its criterion scores (1-5) in the latest grade of the chosen judge;
     with "all judges", the mean of the latest grade of each judge that graded it;
  2. score of one prompt = mean of the answers of that prompt (repetitions, machines);
  3. raw score of a model = mean of its prompt scores. The margin (±) is the 95 % interval of that mean
     (1.96 × standard deviation ÷ √prompts): two models whose intervals overlap are not really apart;
  4. the score that RANKS the models is the adjusted one of app/strengths.py (same as the Overview): gap vs the other
     models on the same tasks, weighted per department and shrunk when few prompts were graded. It also gives the
     tags and the gaps per department and per criterion (see docs/DATA_SCIENCE.md).
"""
from __future__ import annotations

import math
import re
from statistics import mean, median, pstdev

from fastapi import APIRouter

from .. import strengths
from ..config import load_evaluation, load_models, load_prompts
from ..judge import load_judges
from ..state import settings
from .archive import _archive_merged
from .compare import _compare_runs, model_meta
from .usage import cloud_providers

router = APIRouter()

ALL = "all"
VERDICTS = ("pass", "partial", "fail")
# A model graded on fewer prompts than this share of the benchmark is shown as "provisional".
PROVISIONAL_SHARE = 0.5


def _base_runs() -> list[dict]:
    """Answers of the common base (see the module docstring), with their grades."""
    version = load_prompts(settings)["version"]
    runs = [r for r in _compare_runs() if r["version"] == version and not r["stale"]]
    # Same campaign shared several times (<date>_<pc>_c<id>.json): keep the most recent share only.
    latest: dict[tuple, str] = {}
    for r in runs:
        k = r.get("campaign_key") or ""
        m = re.search(r"_c(\d+)\.json$", k)
        ident = (r["pc"], m.group(1)) if m else (k,)
        if ident not in latest or k > latest[ident]:
            latest[ident] = k
    keep = set(latest.values())
    arch = _archive_merged()
    return [r for r in runs if (r.get("campaign_key") or "") in keep
            and not (arch.get(r.get("arch_key") or "") or {}).get("archived")]


# OpenRouter ids are vendor/model with an optional ":variant" that is one word (free, thinking, nitro, exacto…).
# OpenRouter adds variants over time, so the grammar is checked, not a list. Most Ollama tags carry a size or a
# quantization (8b, q4_K_M) or are "latest"; a namespaced Ollama model with a one-word tag (user/model:instruct)
# reads as cloud here unless a run recorded its memory or it is an Ollama model of this PC (docs/DATA_SCIENCE.md).
_CLOUD_VARIANT = re.compile(r"[a-z]+")


def _ollama_ids() -> set[str]:
    """Ids of the `api: ollama` models of this PC (config/models.yaml and, when enabled, the ones found in Ollama)."""
    try:
        return {str(m["id"]) for m in load_models(settings) if m.get("api") == "ollama"}
    except Exception:  # noqa: BLE001
        return set()


def is_local(model: str, rs: list[dict], providers: dict, ollama: set[str]) -> bool:
    """Run by Ollama on a team PC: a run reported the model's memory, or the id is an Ollama model of this PC, a
    Hugging Face link, or an Ollama tag (name:tag) that is neither a known cloud id nor an OpenRouter variant
    (vendor/model:<one word>, see _CLOUD_VARIANT)."""
    if any(r.get("vram_mb") is not None or r.get("ram_model_mb") is not None for r in rs):
        return True
    if model in ollama or model.startswith("hf.co/"):
        return True
    if ":" not in model or model in providers:
        return False
    name, tag = model.rsplit(":", 1)
    return not ("/" in name and tag != "latest" and _CLOUD_VARIANT.fullmatch(tag))


def _grade(r: dict, judge: str) -> dict | None:
    """{score, verdict(s), scores by criterion} of one answer for one judge, or merged over every judge (ALL)."""
    gs = r.get("grades") or {}
    picked = list(gs.values()) if judge == ALL else ([gs[judge]] if judge in gs else [])
    picked = [g for g in picked if g.get("score") is not None]
    if not picked:
        return None
    crit: dict[str, list[float]] = {}
    for g in picked:
        for cid, v in g["scores"].items():
            crit.setdefault(cid, []).append(v)
    return {"score": mean(g["score"] for g in picked), "verdicts": [g["verdict"] for g in picked],
            "judges": [g["label"] for g in picked],
            "scores": {cid: mean(vs) for cid, vs in crit.items()}}


def _margin(xs: list[float]) -> float | None:
    return round(1.96 * pstdev(xs) / math.sqrt(len(xs)), 2) if len(xs) >= 2 else None


def _r2(x):
    return round(x, 2) if x is not None else None


def _entries(runs: list[dict], judge: str, prompts: list[dict], common_ids: set[str] | None = None,
             where: tuple[dict, set[str]] | None = None) -> list[dict]:
    """One row per model × harness, ranked on the judge score (see the module docstring). `where` = (model id ->
    (provider id, label), Ollama ids of this PC), read once per request by the caller; read here when not given."""
    domain_of = {p["id"]: p["domain"] for p in prompts}
    common = [c["id"] for c in _common_criteria()]
    groups: dict[tuple, list[dict]] = {}
    for r in runs:
        groups.setdefault((r["model"], r["harness"]), []).append(r)
    out = []
    providers, ollama = where or (cloud_providers()[1], _ollama_ids())
    pool = []  # graded answers, for the adjusted score and the tags (app/strengths.py)
    for (model, harness), rs in groups.items():
        graded = [(r, g) for r in rs if (g := _grade(r, judge)) and (common_ids is None or r["prompt_id"] in common_ids)]
        pool += [{"config": f"{model}|{harness}", "prompt_id": r["prompt_id"], "domain": domain_of.get(r["prompt_id"], "?"),
                  "judge": {"scores": g["scores"]}} for r, g in graded]
        by_prompt: dict[str, list[float]] = {}
        for r, g in graded:
            by_prompt.setdefault(r["prompt_id"], []).append(g["score"])
        pscores = {pid: mean(xs) for pid, xs in by_prompt.items()}
        verdicts = [v for _, g in graded for v in g["verdicts"]]
        crit = {}
        for cid in common:
            xs = [g["scores"][cid] for _, g in graded if cid in g["scores"]]
            crit[cid] = _r2(mean(xs)) if xs else None
        spec = [v for _, g in graded for cid, v in g["scores"].items() if cid not in common]
        doms: dict[str, list[float]] = {}
        for pid, s in pscores.items():
            doms.setdefault(domain_of.get(pid, "?"), []).append(s)
        costs = [r["cost_usd"] for r in rs if r.get("cost_usd") is not None]
        lats = [r["latency_s"] for r in rs if r.get("latency_s") is not None]
        # Time and cost per department: same rules as latency_s and cost_usd below, on that department's answers.
        usage: dict[str, dict] = {}
        for d in {domain_of.get(r["prompt_id"], "?") for r in rs}:
            drs = [r for r in rs if domain_of.get(r["prompt_id"], "?") == d]
            dl = [r["latency_s"] for r in drs if r.get("latency_s") is not None]
            dc = [r["cost_usd"] for r in drs if r.get("cost_usd") is not None]
            usage[d] = {"latency_s": _r2(median(dl)) if dl else None,
                        "cost_usd": round(mean(dc), 5) if dc and any(dc) else None}
        meta, provider = model_meta(model), providers.get(model, (None, None))
        out.append({
            "model": model, "harness": harness, "answers": len(rs), "graded": len(graded),
            "machines": sorted({r["machine"] or r["pc"] for r in rs}),
            "score": _r2(mean(pscores.values())) if pscores else None,
            "margin": _margin(list(pscores.values())),
            "prompts": len(pscores), "prompts_answered": len({r["prompt_id"] for r in rs}),
            "verdicts": {v: verdicts.count(v) for v in VERDICTS},
            "judges": sorted({j for _, g in graded for j in g["judges"]}),
            "criteria": crit, "specific": _r2(mean(spec)) if spec else None,
            "domains": {d: _r2(mean(xs)) for d, xs in doms.items()},
            "by_prompt": {pid: _r2(s) for pid, s in pscores.items()},
            "domain_usage": usage,
            "latency_s": _r2(median(lats)) if lats else None,
            "cost_usd": round(mean(costs), 5) if costs and any(costs) else None,
            # Local = run by Ollama on a team PC (see is_local); else a paid API in the cloud, where the machine that
            # sent the request does not matter and a cost of 0 means "price not known".
            "local": is_local(model, rs, providers, ollama),
            # cloud provider: id (what code tests) and label (what is shown), None when unknown
            "provider_id": provider[0], "provider": provider[1],
            "origin": meta.get("origin"), "maker": meta.get("maker"),
        })
    sizes: dict[str, int] = {}
    for p in prompts:
        if common_ids is None or p["id"] in common_ids:
            sizes[p["domain"]] = sizes.get(p["domain"], 0) + 1
    adj = strengths.compute(pool, list(dict.fromkeys(p["domain"] for p in prompts)), _common_criteria(), sizes)
    for e in out:
        a = adj.get(f"{e['model']}|{e['harness']}")
        e["raw_score"] = e["score"]
        e["score"] = a["score"] if a else None
        e["tags"] = a["tags"] if a else []
        e["missing"] = a["missing"] if a else []
        e["domain_gaps"] = a["domains"] if a else {}
        e["skill_gaps"] = a["skills"] if a else {}
    total = len(common_ids) if common_ids is not None else len(prompts)
    for e in out:
        e["provisional"] = e["score"] is not None and e["prompts"] < PROVISIONAL_SHARE * total
    out.sort(key=lambda e: (e["score"] is None, -(e["score"] or 0), e["model"]))
    rank = 0
    for e in out:
        if e["score"] is not None:
            rank += 1
            e["rank"] = rank
    return out


def _common_criteria() -> list[dict]:
    """The criteria applied to every prompt (prompts/evaluation.yaml, common_criteria)."""
    for spec in load_evaluation(settings)["prompts"].values():
        return [c for c in spec["criteria"] if c.get("scope") == "common"]
    return []


def _agreement(runs: list[dict], a: str, b: str) -> dict:
    """How much two judges agree, on the answers graded by both."""
    pairs = [(r["grades"][a], r["grades"][b]) for r in runs
             if a in (r.get("grades") or {}) and b in r["grades"]
             and r["grades"][a]["score"] is not None and r["grades"][b]["score"] is not None]
    if not pairs:
        return {"a": a, "b": b, "n": 0}
    xs, ys = [p[0]["score"] for p in pairs], [p[1]["score"] for p in pairs]
    sx, sy = pstdev(xs), pstdev(ys)
    corr = (mean((x - mean(xs)) * (y - mean(ys)) for x, y in zip(xs, ys)) / (sx * sy)) if sx and sy else None
    return {"a": a, "b": b, "n": len(pairs), "mean_diff": _r2(mean(x - y for x, y in zip(xs, ys))),
            "corr": _r2(corr), "same_verdict": _r2(sum(p[0]["verdict"] == p[1]["verdict"] for p in pairs) / len(pairs))}


@router.get("/api/leaderboard")
def leaderboard(judge: str | None = None, common: int = 0):
    """Ranking of every model × harness on the AI judge grades, and the analyses of the Compare tab.
    Default judge: the one that graded the most answers. Judges are never mixed unless asked (judge=all): two judges
    do not grade alike, and they rarely graded the same models."""
    prompts = load_prompts(settings)["prompts"]
    runs = _base_runs()
    judges = {j["id"]: j.get("label", j["id"]) for j in load_judges(settings)["judges"]}
    for r in runs:  # judges of shared grades that are no longer in config/judge.yaml
        for jid, g in (r.get("grades") or {}).items():
            judges.setdefault(jid, g["label"])
    used = [j for j in judges if any(j in (r.get("grades") or {}) for r in runs)]
    if judge != ALL and judge not in used:
        judge = max(used, key=lambda j: sum(1 for r in runs if j in (r.get("grades") or {}))) if used else ALL
    where = (cloud_providers()[1], _ollama_ids())
    full = _entries(runs, judge, prompts, where=where)
    common_ids = None
    if common:
        # Prompts graded for every model that is not provisional (a model with 2 prompts would leave none).
        ranked = [e for e in full if e["score"] is not None and not e["provisional"]]
        common_ids = set.intersection(*(set(e["by_prompt"]) for e in ranked)) if ranked else set()
    entries = _entries(runs, judge, prompts, common_ids, where) if common else full
    # Hardest prompts: mean score of every model on the prompt, and the best model on it.
    hard = []
    for p in prompts:
        sc = [(e["by_prompt"][p["id"]], e) for e in full if p["id"] in e["by_prompt"]]
        if sc:
            best = max(sc, key=lambda x: x[0])
            hard.append({"id": p["id"], "title": p.get("title", p["id"]), "domain": p["domain"],
                         "score": _r2(mean(s for s, _ in sc)), "models": len(sc),
                         "best": {"model": best[1]["model"], "harness": best[1]["harness"], "score": best[0]},
                         "worst": min(s for s, _ in sc)})
    hard.sort(key=lambda h: h["score"])
    return {
        "judge": judge, "common": bool(common), "common_prompts": len(common_ids) if common_ids is not None else None,
        "prompts_version": load_prompts(settings)["version"], "prompts_total": len(prompts),
        "answers": len(runs), "graded": sum(1 for r in runs if _grade(r, ALL)),
        "judges": [{"id": j, "label": judges[j], "graded": sum(1 for r in runs if j in (r.get("grades") or {}))}
                   for j in used],
        "criteria": [{"id": c["id"], "label": c["label"]} for c in _common_criteria()],
        "min_runs": strengths.MIN_RUNS,
        "domains": list(dict.fromkeys(p["domain"] for p in prompts)),
        "entries": entries,
        # Analysis: the same ranking judge by judge, and how far the judges agree.
        "by_judge": {j: _entries(runs, j, prompts, where=where) for j in used},
        "agreement": [_agreement(runs, a, b) for i, a in enumerate(used) for b in used[i + 1:]],
        "hardest": hard,
    }


@router.get("/api/judge-criteria")
def judge_criteria():
    """What the AI judges grade (prompts/evaluation.yaml) and who the judges are (config/judge.yaml)."""
    ev = load_evaluation(settings)["prompts"]
    cfg = load_judges(settings)
    prompts = []
    for p in load_prompts(settings)["prompts"]:
        spec = ev.get(p["id"])
        if spec:
            prompts.append({"id": p["id"], "title": p.get("title", p["id"]), "domain": p["domain"],
                            "harness": spec["harness"], "tools": spec["tools"],
                            "criteria": [{k: c.get(k) for k in ("id", "label", "description")}
                                         for c in spec["criteria"] if c.get("scope") == "specific"]})
    return {"common": [{k: c.get(k) for k in ("id", "label", "description")} for c in _common_criteria()],
            "prompts": prompts, "default": cfg.get("default"),
            "judges": [{"id": j["id"], "label": j.get("label", j["id"]), "families": j.get("families") or []}
                       for j in cfg["judges"]]}
