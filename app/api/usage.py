"""Usage tab: tokens burned and money spent on paid cloud APIs (Scaleway, OpenRouter), for the team and per person.

Sources, counted once each:
- the campaigns of this PC (local database): every finished run (success and error) and every AI judge grade;
- the campaigns shared by the other PCs (branch `resultats`): their successful runs, the grades written with them
  and, since 04/12/2026, the tokens of their failed runs. A campaign shared several times counts once (latest file).
Local models (Ollama) cost nothing: their tokens count, their cost is 0. A paid model is one with a cost > 0;
a cloud model without a published price (config/cloud-catalog.yaml) is shown as such, at $0. Each model carries the
id and label of its provider (cloud_providers below), None when unknown; total.by_provider sums the run cost per
provider (paid models only, unknown provider under None, the AI judge cost apart in total.judge_cost).
"""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter

from .. import cloud
from ..share import author, pc_name
from ..state import db, settings, share
from .common import clean_run

router = APIRouter()


def _num(v) -> float:
    """A number from the database or from a file of another PC (untrusted): anything else counts as 0."""
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v >= 0 else 0.0


def cloud_providers() -> tuple[float, dict[str, tuple[str | None, str]]]:
    """(€ -> $ rate, model id -> (provider id, provider label)), read through cloud.providers() and
    cloud.provider_labels() (never the YAML directly); the Usage tab and the leaderboard share it.
    The rate turns Scaleway's € prices into the $ costs of the app (OpenRouter has no rate: the last one set wins).
    The labels cover the catalog, config/models.yaml and the models added by search; the provider id is None for a
    config/models.yaml label that names no catalog provider. A broken config gives the default rate and no provider."""
    rate, out = 1.15, {}
    try:
        provs = cloud.providers(settings)
        for p in provs:
            if p.get("eur_to_usd"):
                rate = float(p["eur_to_usd"])
        ids = {str(p.get("label") or p["id"]): str(p["id"]) for p in provs}
        out = {m: (ids.get(label), label) for m, label in cloud.provider_labels(settings).items()}
    except Exception:  # noqa: BLE001 — a broken catalog must not break the page
        pass
    return rate, out


def _latest_files() -> list[dict]:
    """Shared campaign files of the other PCs, one per campaign (a campaign shared again replaces its old file)."""
    mine = {Path(c["share_file"]).name for c in db.query("SELECT share_file FROM campaigns WHERE share_file IS NOT NULL")}
    latest: dict[tuple, dict] = {}
    for fl in share.files():
        if fl["file"] in mine:
            continue  # a campaign of this PC: counted from the local database
        m = re.search(r"_c(\d+)\.json$", fl["file"])
        ident = (str(fl.get("pc")), m.group(1)) if m else (fl["file"],)
        if ident not in latest or fl["file"] > latest[ident]["file"]:
            latest[ident] = fl
    return list(latest.values())


def entries() -> list[dict]:
    """One line per run: who launched it, PC, model, harness, status, tokens and cost of the run and of its grades."""
    me, my_pc = author() or pc_name(), pc_name()
    judged: dict[int, dict] = {}
    for g in db.query("SELECT run_id, tokens_in, tokens_out, cost_usd FROM judgments"):
        j = judged.setdefault(g["run_id"], {"tokens": 0.0, "cost": 0.0, "grades": 0})
        j["tokens"] += _num(g["tokens_in"]) + _num(g["tokens_out"])
        j["cost"] += _num(g["cost_usd"])
        j["grades"] += 1
    out = []
    for r in db.query("SELECT id, campaign_id, model, harness, status, tokens_in, tokens_out, cost_usd FROM runs "
                      "WHERE status IN ('success', 'error')"):
        j = judged.get(r["id"], {})
        out.append({"who": me, "pc": my_pc, "campaign": f"{my_pc}#{r['campaign_id']}", "model": r["model"],
                    "harness": r["harness"], "status": r["status"], "tokens_in": _num(r["tokens_in"]),
                    "tokens_out": _num(r["tokens_out"]), "cost": _num(r["cost_usd"]),
                    "judge_tokens": j.get("tokens", 0.0), "judge_cost": j.get("cost", 0.0), "grades": j.get("grades", 0)})
    for fl in _latest_files():
        who, pc = str(fl.get("author") or fl.get("pc") or "?")[:80], str(fl.get("pc") or "?")[:80]
        camp = f"{pc}#{fl['file']}"
        for r in (clean_run(x) for x in fl.get("runs") or [] if isinstance(x, dict)):
            gs = r.get("judgments") or []
            out.append({"who": who, "pc": pc, "campaign": camp, "model": r.get("model") or "?",
                        "harness": r.get("harness") or "?", "status": "success", "tokens_in": _num(r.get("tokens_in")),
                        "tokens_out": _num(r.get("tokens_out")), "cost": _num(r.get("cost_usd")),
                        "judge_tokens": sum(_num(g.get("tokens_in")) + _num(g.get("tokens_out")) for g in gs),
                        "judge_cost": sum(_num(g.get("cost_usd")) for g in gs), "grades": len(gs)})
        for f in (x for x in fl.get("failures") or [] if isinstance(x, dict)):
            out.append({"who": who, "pc": pc, "campaign": camp, "model": str(f.get("model") or "?")[:200],
                        "harness": str(f.get("harness") or "?")[:80], "status": "error",
                        "tokens_in": _num(f.get("tokens_in")), "tokens_out": _num(f.get("tokens_out")),
                        "cost": _num(f.get("cost_usd")), "judge_tokens": 0.0, "judge_cost": 0.0, "grades": 0})
    return out


def _add(acc: dict, e: dict) -> None:
    acc["runs"] += 1
    acc["errors"] += e["status"] == "error"
    acc["tokens_in"] += e["tokens_in"]
    acc["tokens_out"] += e["tokens_out"]
    acc["cost"] += e["cost"]
    acc["judge_tokens"] += e["judge_tokens"]
    acc["judge_cost"] += e["judge_cost"]
    acc["grades"] += e["grades"]
    if e["cost"] > 0:
        acc["paid_tokens"] += e["tokens_in"] + e["tokens_out"]


def _new() -> dict:
    return {"runs": 0, "errors": 0, "tokens_in": 0.0, "tokens_out": 0.0, "cost": 0.0, "paid_tokens": 0.0,
            "judge_tokens": 0.0, "judge_cost": 0.0, "grades": 0}


def _done(acc: dict) -> dict:
    acc["tokens"] = acc["tokens_in"] + acc["tokens_out"]
    acc["total_tokens"] = acc["tokens"] + acc["judge_tokens"]  # runs + AI judge
    acc["total_cost"] = acc["cost"] + acc["judge_cost"]
    for k in ("tokens_in", "tokens_out", "tokens", "paid_tokens", "judge_tokens", "total_tokens"):
        acc[k] = int(acc[k])
    for k in ("cost", "judge_cost", "total_cost"):
        acc[k] = round(acc[k], 6)
    return acc


@router.get("/api/usage")
def usage():
    """Totals, ranking per person (who launched the campaigns) and per model."""
    es = entries()
    me = author() or pc_name()
    total, people, models = _new(), {}, {}
    for e in es:
        _add(total, e)
        p = people.setdefault(e["who"], {**_new(), "who": e["who"], "me": e["who"] == me, "pcs": set(), "campaigns": set()})
        p["pcs"].add(e["pc"])
        p["campaigns"].add(e["campaign"])
        _add(p, e)
        m = models.setdefault(e["model"], {**_new(), "model": e["model"], "people": set()})
        m["people"].add(e["who"])
        _add(m, e)
    for p in people.values():
        p["pcs"], p["campaigns"] = len(p["pcs"]), len(p["campaigns"])
    rate, providers = cloud_providers()
    by_provider: dict[str | None, dict] = {}
    for m in models.values():
        m["people"] = len(m["people"])
        m["paid"] = m["cost"] > 0  # cost measured: a paid API
        # None when unknown (e.g. a teammate's model not configured here); a catalog model is always known
        m["provider_id"], m["provider"] = providers.get(m["model"], (None, None))
        m["cloud"] = m["paid"] or m["provider"] is not None  # price may be unpublished
        if m["paid"]:  # run cost per provider; a paid model of an unknown provider goes under None ("Cloud")
            b = by_provider.setdefault(m["provider"], {"provider": m["provider"], "provider_id": m["provider_id"],
                                                       "cost": 0.0})
            b["cost"] += m["cost"]
    total["by_provider"] = [{**b, "cost": round(b["cost"], 6)}
                            for b in sorted(by_provider.values(), key=lambda b: -b["cost"])]
    return {"total": {**_done(total), "people": len(people), "campaigns": len({e["campaign"] for e in es})},
            "people": sorted((_done(p) for p in people.values()), key=lambda p: -p["total_tokens"]),
            "models": sorted((_done(m) for m in models.values()), key=lambda m: -m["total_tokens"]),
            "eur_to_usd": rate}
