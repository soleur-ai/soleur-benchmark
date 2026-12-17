"""Compare tab: runs of this PC and of the team in one format, leaderboard, failures, config details."""
from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import APIRouter

from .. import machine as machine_info
from .. import model_summary, strengths
from ..cloud import known_prices
from ..config import effective_version, load_evaluation, load_prompts
from ..judge import good_judgments, grade_score
from ..share import pc_name
from ..state import db, machine_cache, settings, share
from ..stats import aggregate
from .common import clean_run, parse_files, stale_harness
from .criteria import VERDICTS, list_reviews
from .ollama import load_catalog

router = APIRouter()


COMPARE_COLS = ("model", "harness", "prompt_id", "domain", "repetition", "num_ctx", "latency_s", "ttft_s", "tokens_in",
                "tokens_out", "tokens_estimated", "tokens_per_s", "passed", "finish_reason", "gpu_pct", "vram_mb",
                "llm_calls", "cpu_pct", "gpu_util_pct", "vram_peak_mb", "ram_model_mb", "attempts", "cost_usd")


def _compare_runs(with_text: bool = False) -> list[dict]:
    """Essais réussis de ce PC et de l'équipe, au même format. Une campagne de ce PC déjà partagée n'est comptée
    qu'une fois. Groupe comparable = même version du benchmark et même fenêtre de contexte.
    version = effective_version: an answer to a prompt unchanged since its campaign counts as current."""
    me = pc_name()
    out, shared = [], set()
    pset = load_prompts(settings)
    camps = {c["id"]: c for c in db.query("SELECT id, name, prompts_version, config_json, machine_json, share_file, created_at "
                                          "FROM campaigns")}
    cur = machine_cache or None
    grades = good_judgments(db, settings)
    prices = known_prices(settings)
    for r in db.query("SELECT * FROM runs WHERE status='success'"):
        c = camps.get(r["campaign_id"])
        if not c:
            continue
        mach = json.loads(c["machine_json"]) if c["machine_json"] else cur
        out.append(_compare_row({**r, "judgments": grades.get(r["id"], [])}, me, None, c["name"],
                                effective_version(pset, c, r["prompt_id"]),
                                mach, with_text, c["created_at"], f"{me}#{c['id']}",
                                Path(c["share_file"]).name if c["share_file"] else f"pc:{me}:{c['id']}", prices))
    for c in camps.values():
        if c["share_file"]:
            shared.add(Path(c["share_file"]).name)
    for fl in share.files():
        if fl["file"] in shared:
            continue
        camp = fl.get("campaign") if isinstance(fl.get("campaign"), dict) else {}
        for r in (x for x in fl.get("runs") or [] if isinstance(x, dict)):
            out.append(_compare_row(r, fl.get("pc", "?"), fl.get("author"), camp.get("name"),
                                    effective_version(pset, camp, str(r.get("prompt_id"))),
                                    fl.get("machine"), with_text, camp.get("created_at"), fl["file"], fl["file"], prices))
    return out


# Causes d'échec, de la plus précise à la plus vague (le premier motif trouvé dans le message l'emporte), avec ce
# qu'il faut faire. Les messages viennent de runner.py / campaigns.py.
FAILURE_CAUSES = [
    ("context", "Fenêtre de contexte trop petite",
     ("fenêtre de contexte", "contexte trop petit", "output-limit", "truncated"),
     "relancer avec une fenêtre de contexte plus grande (16 384 tokens au moins avec un harnais)"),
    ("timeout", "Temps limite dépassé",
     ("temps limite dépassé", "timeout", "timed out", "readtimeout"),
     "modèle trop lent sur cette machine : augmenter REQUEST_TIMEOUT / HARNESS_TIMEOUT ou prendre un modèle plus petit"),
    ("wrong_model", "Le harnais n'a pas utilisé le modèle choisi",
     ("jamais appelé le modèle",), "vérifier la configuration du harnais (service déjà lancé, autre modèle)"),
    ("missing", "Harnais ou modèle absent",
     ("pas installé", "introuvable", "non installé"), "installer le harnais (onglet Harnais) ou le modèle (onglet Modèles)"),
    ("empty", "Réponse vide", ("réponse vide", "sortie vide", "empty answer"),
     "often a model that keeps reasoning without concluding: run it again; for a local model, a larger context "
     "window; for an online model, a larger max_tokens (config/cloud-catalog.yaml)"),
    ("output", "Sortie du harnais illisible", ("illisible",), "version du harnais différente de celle prévue (onglet Harnais)"),
    ("server", "Serveur de modèles injoignable ou en erreur",
     ("http ", "connecterror", "connection", "connexion", "all connection attempts failed", "ollama"),
     "vérifier qu'Ollama tourne (relancer start.bat / ./start.sh)"),
    ("restart", "Interrompu (application redémarrée)", ("interrompu par un redémarrage",), "relancer les essais en erreur"),
    ("crash", "Le harnais s'est arrêté en erreur", ("code de sortie",), "lire le message : souvent une option ou une config refusée"),
]


def failure_cause(msg: str | None) -> tuple[str, str, str]:
    """(code, libellé, que faire) d'un message d'erreur d'essai."""
    m = (msg or "").lower()
    for code, label, keys, todo in FAILURE_CAUSES:
        if any(k in m for k in keys):
            return code, label, todo
    return "other", "Autre erreur", "lire le message de l'essai"


def _short_error(msg: str | None) -> str:
    """Dernière tentative seulement, sans le JSON brut des harnais : de quoi comprendre en une ligne."""
    last = re.split(r"\[essai \d+\] ", msg or "")[-1].strip()
    last = re.sub(r"\{.*\}", "…", last, flags=re.S)
    return (last[:280] + "…") if len(last) > 280 else last


def _failure_runs() -> list[dict]:
    """Essais en échec de ce PC et de l'équipe (clé « failures » des fichiers partagés), avec leur cause."""
    me = pc_name()
    out, shared = [], set()
    pset = load_prompts(settings)
    camps = {c["id"]: c for c in db.query("SELECT id, prompts_version, config_json, machine_json, share_file, created_at "
                                          "FROM campaigns")}
    for c in camps.values():
        if c["share_file"]:
            shared.add(Path(c["share_file"]).name)

    def row(r, pc, who, version, mach, date):
        code, label, todo = failure_cause(r.get("error"))
        x = {k: r.get(k) for k in ("model", "harness", "prompt_id", "domain", "repetition", "num_ctx", "attempts")}
        x.update(pc=pc, who=who or pc, machine=machine_info.label(mach) if isinstance(mach, dict) else None,
                 version=version, date=str(date)[:10] if date else None, group=f"{version}|{r.get('num_ctx') or ''}",
                 stale=False, cause=code, cause_label=label, todo=todo, error=_short_error(r.get("error")))
        x["key"] = config_key(x)
        return x

    for r in db.query("SELECT * FROM runs WHERE status='error'"):
        c = camps.get(r["campaign_id"])
        if c:
            out.append(row(r, me, None, effective_version(pset, c, r["prompt_id"]),
                           json.loads(c["machine_json"]) if c["machine_json"] else machine_cache, c["created_at"]))
    for fl in share.files():
        if fl["file"] in shared:
            continue
        camp = fl.get("campaign") if isinstance(fl.get("campaign"), dict) else {}
        for r in (x for x in fl.get("failures") or [] if isinstance(x, dict)):
            if all(isinstance(r.get(k), str) for k in ("model", "harness", "prompt_id")):
                r = {**r, "domain": str(r.get("domain") or ""), "error": str(r.get("error") or "")[:1500],
                     **{k: r.get(k) if isinstance(r.get(k), (int, float)) else None for k in ("repetition", "num_ctx", "attempts")}}
                out.append(row(r, str(fl.get("pc") or "?"), fl.get("author"), effective_version(pset, camp, r["prompt_id"]),
                               fl.get("machine"), camp.get("created_at")))
    return out


def _compare_row(r, pc, who, camp_name, version, mach, with_text, date=None, camp_key=None, arch_key=None, prices=None):
    r = clean_run(r) if "checks_json" not in r else r
    row = {k: r.get(k) for k in COMPARE_COLS}
    # Cloud answer made while its price was unknown (cost stored as 0 or empty): cost from its tokens and today's price.
    price = (prices or {}).get(row["model"])
    if price and not row["cost_usd"] and (row["tokens_in"] or row["tokens_out"]):
        row["cost_usd"] = round(((row["tokens_in"] or 0) * price[0] + (row["tokens_out"] or 0) * price[1]) / 1_000_000, 6)
    row.update(pc=pc, who=who or pc, campaign=camp_name, campaign_key=camp_key, arch_key=arch_key, version=version,
               machine=machine_info.label(mach),
               date=str(date)[:10] if date else None,
               stale=stale_harness(r),
               group=f"{version}|{r.get('num_ctx') or ''}")
    # AI judge: latest good grade of the answer (newest first), as verdict + mean score /5; all grades with the text.
    js = r.get("judgments") or []
    row["judge"] = ({"judge": js[0]["judge"], "label": js[0]["judge_label"], "verdict": js[0]["verdict"],
                     "score": grade_score(js[0]),
                     "scores": {x["id"]: x["score"] for x in js[0].get("scores") or [] if isinstance(x, dict)}} if js else None)
    # Latest grade of each judge (judgments are newest first): the leaderboard ranks on them, judge by judge.
    row["grades"] = {}
    for g in js:
        if g["judge"] not in row["grades"]:
            row["grades"][g["judge"]] = {"label": g["judge_label"], "verdict": g["verdict"], "score": grade_score(g),
                                         "scores": {x["id"]: x["score"] for x in g.get("scores") or []
                                                    if isinstance(x.get("score"), (int, float))}}
    if with_text:
        row["judgments"] = js
        row["response"] = r.get("response")
        row["checks"] = r["checks"] if "checks" in r else json.loads(r.get("checks_json") or "[]")
        row["files"] = parse_files(r["files"] if "files" in r else r.get("files_json"))
    return row


@router.get("/api/compare")
def compare(group: str | None = None, domain: str | None = None, pc: str | None = None):
    """Agrégats par modèle × harnais × PC dans un groupe comparable (choisi, sinon le plus fourni)."""
    runs = _compare_runs()
    groups: dict[str, dict] = {}
    for r in runs:
        g = groups.setdefault(r["group"], {"id": r["group"], "version": r["version"], "num_ctx": r["num_ctx"], "runs": 0})
        g["runs"] += 1
    glist = sorted(groups.values(), key=lambda g: -g["runs"])
    sel = group if group in groups else (glist[0]["id"] if glist else None)
    pool = [r for r in runs if r["group"] == sel]
    pcs = sorted({(r["pc"], r["who"], r["machine"]) for r in pool})
    pool = [r for r in pool if (not domain or r["domain"] == domain) and (not pc or r["pc"] == pc)]
    for r in pool:
        r["status"] = "success"
    aggs = aggregate(pool, ("model", "harness", "pc", "stale"))  # essais « à refaire » à part, jamais mélangés
    mach = {p[0]: (p[1], p[2]) for p in pcs}
    for a in aggs:
        a["who"], a["machine"] = mach.get(a["pc"], (a["pc"], None))
    return {"groups": glist, "group": sel, "pcs": [{"pc": p, "who": w, "machine": m} for p, w, m in pcs],
            "aggregates": aggs, "prompts": sorted({r["prompt_id"] for r in pool})}


@router.get("/api/compare/responses")
def compare_responses(prompt_id: str, group: str | None = None, pc: str | None = None):
    """Réponses de tous les modèles × harnais × PC à un même prompt, pour les lire côte à côte."""
    pc = None if pc == ALL else pc
    runs = [r for r in _compare_runs(with_text=True) if r["prompt_id"] == prompt_id and (not group or r["group"] == group)
            and (not pc or r["pc"] == pc)]
    runs.sort(key=lambda r: (r["model"], r["harness"], r["pc"], r["stale"], r["repetition"] or 0))
    return runs


@router.get("/api/compare/campaigns")
def compare_campaigns():
    """Campagnes (de ce PC et de l'équipe) qui ont des réponses réussies : pour la vue simple de Comparer."""
    camps: dict[str, dict] = {}
    for r in _compare_runs():
        if r["stale"] or not r.get("campaign_key"):
            continue
        c = camps.setdefault(r["campaign_key"], {"key": r["campaign_key"], "name": r["campaign"], "date": r["date"],
                                                 "pc": r["pc"], "who": r["who"], "machine": r["machine"],
                                                 "version": r["version"], "runs": 0, "configs": set(), "prompts": set()})
        c["runs"] += 1
        c["configs"].add((r["model"], r["harness"]))
        c["prompts"].add(r["prompt_id"])
    # Une même campagne partagée plusieurs fois (<date>_<pc>_c<id>.json) : on garde le partage le plus récent.
    latest: dict[tuple, str] = {}
    for k, c in camps.items():
        m = re.search(r"_c(\d+)\.json$", k)
        ident = (c["pc"], m.group(1)) if m else (k,)
        if ident not in latest or k > latest[ident]:
            latest[ident] = k
    out = [{**c, "configs": len(c["configs"]), "models": len({m for m, _ in c["configs"]}),
            "harnesses": sorted({h for _, h in c["configs"]}), "prompts": sorted(c["prompts"])}
           for k, c in camps.items() if k in latest.values()]
    return sorted(out, key=lambda c: (c["date"] or "", c["key"]), reverse=True)


# ---------- Comparer : synthèse, duel et détail d'une configuration ----------
ALL = "*"  # filtre « toutes les machines »


def config_key(r: dict) -> str:
    """Une configuration = modèle × harnais × machine (essais « à refaire » à part : jamais mélangés)."""
    return "|".join([r["model"], r["harness"], r["pc"], "x" if r.get("stale") else ""])


def _review_counts() -> dict[tuple, dict]:
    """Avis manuels de l'équipe, comptés par configuration (tous prompts et critères confondus)."""
    out: dict[tuple, dict] = {}
    try:
        revs = list_reviews()["reviews"]
    except Exception:  # noqa: BLE001 — les avis ne doivent jamais empêcher d'afficher la synthèse
        return out
    for rv in revs:
        if rv.get("verdict") in VERDICTS:
            c = out.setdefault((rv["model"], rv["harness"], rv["pc"]), {"ok": 0, "ko": 0, "doute": 0})
            c[rv["verdict"]] += 1
    return out


def _select_group(runs: list[dict], group: str | None) -> tuple[list[dict], str | None]:
    groups: dict[str, dict] = {}
    for r in runs:
        g = groups.setdefault(r["group"], {"id": r["group"], "version": r["version"], "num_ctx": r["num_ctx"], "runs": 0,
                                           "first": None, "last": None})
        g["runs"] += 1
        if r.get("date"):
            g["first"] = min(g["first"] or r["date"], r["date"])
            g["last"] = max(g["last"] or r["date"], r["date"])
    current = load_prompts(settings)["version"]
    for g in groups.values():
        g["current"] = g["version"] == current  # prompts identiques à ceux du dépôt aujourd'hui
    # Prompts actuels d'abord, puis le groupe le plus fourni.
    glist = sorted(groups.values(), key=lambda g: (not g["current"], -g["runs"]))
    return glist, (group if group in groups else (glist[0]["id"] if glist else None))


@router.get("/api/summary")
def summary(group: str | None = None, pc: str | None = None, harness: str | None = None,
            domain: str | None = None, stale: int = 0, origin: str | None = None):
    """Synthèse de l'onglet Comparer : une ligne par configuration (modèle × harnais × machine), conformité par
    département, durée et vitesse (médiane et étendue), échecs et leurs causes, tokens consommés, charge de la machine,
    gouvernance du modèle (origine, licence), avis de l'équipe.
    Machine par défaut : ce PC s'il a des résultats, sinon la machine la plus fournie (la vitesse dépend surtout de la
    machine : on ne mélange les machines que si on le demande, pc=*)."""
    from ..stats import spread
    runs, fails = _compare_runs(), _failure_runs()
    glist, sel = _select_group(runs + fails, group)
    if group:
        pool = [r for r in runs if r["group"] == sel]
        fpool = [f for f in fails if f["group"] == sel]
    else:  # no "test conditions" to pick: every context window of the current prompts
        current = load_prompts(settings)["version"]
        pool = [r for r in runs if r["version"] == current]
        fpool = [f for f in fails if f["version"] == current]
    by_pc: dict[str, dict] = {}
    for r in pool + fpool:
        p = by_pc.setdefault(r["pc"], {"pc": r["pc"], "who": r["who"], "machine": r["machine"], "runs": 0})
        p["runs"] += 1
        p["machine"] = p["machine"] or r["machine"]
    if pc is None:
        me = pc_name()
        pc = me if me in by_pc else (max(by_pc.values(), key=lambda p: p["runs"])["pc"] if by_pc else ALL)
    harnesses = sorted({r["harness"] for r in pool + fpool}, key=lambda h: (h != "direct", h))
    prompts = load_prompts(settings)["prompts"]
    domains = list(dict.fromkeys(p["domain"] for p in prompts))
    per_domain = {d: [p["id"] for p in prompts if p["domain"] == d] for d in domains}
    meta = {m: model_meta(m) for m in {r["model"] for r in pool + fpool}}

    def keep(r):
        return ((pc == ALL or r["pc"] == pc) and (not harness or r["harness"] == harness)
                and (not domain or r["domain"] == domain) and (stale or not r["stale"])
                and (not origin or meta[r["model"]].get("origin") == origin))
    flt, ffl = [r for r in pool if keep(r)], [f for f in fpool if keep(f)]
    revs = _review_counts()
    groups: dict[str, list[dict]] = {}
    fgroups: dict[str, list[dict]] = {}
    for r in flt:
        groups.setdefault(config_key(r), []).append(r)
    for f in ffl:
        fgroups.setdefault(f["key"], []).append(f)
    rows = []
    for key in list(groups) + [k for k in fgroups if k not in groups]:
        rs, fs = groups.get(key, []), fgroups.get(key, [])
        r0 = (rs or fs)[0]
        checked = [r for r in rs if r["passed"] is not None]
        doms = {}
        for d in domains:
            dr = [r for r in rs if r["domain"] == d]
            dc = [r for r in dr if r["passed"] is not None]
            doms[d] = {"runs": len(dr), "checked": len(dc), "passed": sum(1 for r in dc if r["passed"] == 1),
                       "failed": sum(1 for f in fs if f["domain"] == d),
                       "prompts": len({r["prompt_id"] for r in dr}), "prompts_total": len(per_domain[d])}
        causes: dict[str, int] = {}
        for f in fs:
            causes[f["cause"]] = causes.get(f["cause"], 0) + 1
        tin = [r["tokens_in"] for r in rs if r["tokens_in"] is not None]
        tout = [r["tokens_out"] for r in rs if r["tokens_out"] is not None]
        passed = sum(1 for r in checked if r["passed"] == 1)
        total_tokens = sum(tin) + sum(tout)
        graded = [r["judge"] for r in rs if r.get("judge")]
        gscores = [g["score"] for g in graded if g["score"] is not None]
        rows.append({
            "key": key, "model": r0["model"], "harness": r0["harness"], "pc": r0["pc"], "who": r0["who"],
            "machine": r0["machine"], "stale": r0["stale"], "runs": len(rs), "failed": len(fs), "causes": causes,
            "prompts": len({r["prompt_id"] for r in rs}),
            "prompts_total": sum(len(per_domain[d]) for d in domains if not domain or d == domain),
            "checked": len(checked), "passed": passed,
            "pass_rate": (passed / len(checked)) if checked else None,
            "cut": sum(1 for r in rs if r["finish_reason"] == "length"),
            "latency_s": spread([r["latency_s"] for r in rs]), "tokens_per_s": spread([r["tokens_per_s"] for r in rs]),
            "tokens_out": spread([r["tokens_out"] for r in rs]), "tokens_in": spread([r["tokens_in"] for r in rs]),
            "ttft_s": spread([r["ttft_s"] for r in rs]), "llm_calls": spread([r["llm_calls"] for r in rs]),
            # Tokens consommés : tous les essais réussis ; par réussite = total ÷ essais conformes (contrôles passés).
            "tokens_total": total_tokens if rs else None,
            "tokens_per_success": round(total_tokens / passed) if passed else None,
            "tokens_estimated": any(r["tokens_estimated"] for r in rs),
            "cpu_pct": spread([r["cpu_pct"] for r in rs]), "gpu_util_pct": spread([r["gpu_util_pct"] for r in rs]),
            "vram_mb": spread([r["vram_mb"] for r in rs]), "gpu_pct": spread([r["gpu_pct"] for r in rs]),
            "ram_model_mb": spread([r["ram_model_mb"] for r in rs]), "vram_peak_mb": spread([r["vram_peak_mb"] for r in rs]),
            "reps": max(((r["repetition"] or 1) for r in rs), default=0), "meta": meta[r0["model"]],
            # AI judge grades of these answers (latest grade of each): verdicts and mean score /5.
            "judge": {"graded": len(graded), "score": round(sum(gscores) / len(gscores), 2) if gscores else None,
                      **{v: sum(1 for g in graded if g["verdict"] == v) for v in ("pass", "partial", "fail")},
                      "judges": sorted({g["label"] for g in graded})},
            "domains": doms, "reviews": revs.get((r0["model"], r0["harness"], r0["pc"]), {"ok": 0, "ko": 0, "doute": 0}),
            # Par prompt : pour comparer deux configurations sur les seuls prompts testés des deux côtés.
            "by_prompt": {pid: {"n": len(xs), "failed": sum(1 for f in fs if f["prompt_id"] == pid),
                                "checked": sum(1 for x in xs if x["passed"] is not None),
                                "passed": sum(1 for x in xs if x["passed"] == 1),
                                "latency_s": spread([x["latency_s"] for x in xs])["median"],
                                "tokens_in": spread([x["tokens_in"] for x in xs])["median"],
                                "tokens_out": spread([x["tokens_out"] for x in xs])["median"],
                                "llm_calls": spread([x["llm_calls"] for x in xs])["median"]}
                          for pid in {r["prompt_id"] for r in rs} | {f["prompt_id"] for f in fs}
                          for xs in [[r for r in rs if r["prompt_id"] == pid]]},
        })
    rows.sort(key=lambda x: (mname_key(x["model"]), x["harness"] != "direct", x["harness"], x["pc"]))
    # Même modèle sans harnais sur chaque machine : la seule comparaison de vitesse entre PC qui ait un sens.
    profile: dict[str, dict] = {}
    for r in pool:
        if r["harness"] == "direct" and not r["stale"]:
            profile.setdefault(r["model"], {}).setdefault(r["pc"], []).append(r)
    machine_profile = [{"model": m, "pcs": {p: {"tokens_per_s": spread([x["tokens_per_s"] for x in xs])["median"],
                                                 "latency_s": spread([x["latency_s"] for x in xs])["median"], "runs": len(xs)}
                                             for p, xs in pcs.items()}}
                       for m, pcs in sorted(profile.items()) if len(pcs) > 1]
    return {"groups": glist, "group": sel, "pc": pc, "pcs": sorted(by_pc.values(), key=lambda p: -p["runs"]),
            "harnesses": harnesses, "domains": domains,
            "origins": sorted({m.get("origin") for m in meta.values() if m.get("origin")}),
            "prompts": [{"id": p["id"], "title": p.get("title", p["id"]), "domain": p["domain"]} for p in prompts],
            "stale_hidden": 0 if stale else sum(1 for r in pool if r["stale"] and (pc == ALL or r["pc"] == pc)),
            "rows": rows, "machine_profile": machine_profile,
            "causes": [{"code": c, "label": lab, "todo": t} for c, lab, _, t in FAILURE_CAUSES]
                      + [{"code": "other", "label": "Autre erreur", "todo": "lire le message de l'essai"}],
            "failures": sorted(ffl, key=lambda f: (f["key"], f["prompt_id"], f["repetition"] or 0))}


def strengths_data(group: str | None = None) -> dict:
    """Strengths and weaknesses of every model x harness, from the AI judge grades of every PC of the team (not
    only this one). Same group of runs as the Overview leaderboard (current prompts first)."""
    runs = [r for r in _compare_runs() if not r["stale"] and r.get("judge")]
    glist, sel = _select_group(runs, group)
    pool = [{**r, "config": f"{r['model']}|{r['harness']}"} for r in runs if r["group"] == sel]
    prompts = load_prompts(settings)["prompts"]
    domains = list(dict.fromkeys(p["domain"] for p in prompts))
    sizes = {d: sum(1 for p in prompts if p["domain"] == d) for d in domains}
    spec = load_evaluation(settings)["prompts"]
    skills = next(([{"id": c["id"], "label": c.get("label", c["id"])} for c in p["criteria"] if c.get("scope") == "common"]
                   for p in spec.values()), [])
    return {"group": sel, "domains": domains, "skills": skills, "min_runs": strengths.MIN_RUNS, "configs": strengths.compute(pool, domains, skills, sizes)}


@router.get("/api/strengths")
def strengths_route(group: str | None = None):
    data = strengths_data(group)
    for config, sm in model_summary.fresh_summaries(db, data["configs"]).items():  # AI judge profile, if made
        data["configs"][config]["summary"] = sm
    return data


_meta_cache: dict = {"mtime": None, "map": {}}


def model_meta(model: str) -> dict:
    """Gouvernance d'un modèle d'après config/catalog.yaml : éditeur, origine (europe | usa | chine), licence."""
    path = settings.config_dir / "catalog.yaml"
    try:
        mt = path.stat().st_mtime
    except OSError:
        return {}
    if _meta_cache["mtime"] != mt:
        mp: dict[str, dict] = {}
        for f in load_catalog().get("models", []):
            info = {k: f.get(k) for k in ("family", "maker", "origin", "license")}
            for v in f.get("variants") or []:
                mp[v["pull"]] = info
                mp.setdefault(v["pull"].split(":")[0], info)  # même famille, autre taille
        _meta_cache.update(mtime=mt, map=mp)
    mp = _meta_cache["map"]
    return mp.get(model) or mp.get(model.removesuffix(":latest")) or mp.get(model.split(":")[0]) or {}


def mname_key(model: str) -> str:
    return model.rsplit("/", 1)[-1].lower()


@router.get("/api/config-runs")
def config_runs(key: str, group: str | None = None):
    """Tous les essais réussis d'une configuration (réponses comprises), pour les vues Duel et Détail."""
    runs = [r for r in _compare_runs(with_text=True) if config_key(r) == key and (not group or r["group"] == group)]
    runs.sort(key=lambda r: (r["prompt_id"], r["repetition"] or 0))
    return runs
