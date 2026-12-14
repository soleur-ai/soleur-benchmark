"""Campaigns of this PC: create, list, follow live, retry, stop, delete, share one."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import machine as machine_info
from ..config import campaign_current, load_prompts
from ..judge import criteria_version, get_judge, judge_ready, shared_judgments
from ..state import current_machine, db, manager, settings
from .common import STALE_HARNESS_SQL, parse_files
from .team import share_campaign

router = APIRouter()


class CampaignIn(BaseModel):
    name: str = ""
    models: list[str]
    harnesses: list[str]
    prompts: list[str] | None = None  # ids ; sinon filtré par `domains`
    domains: list[str] | None = None  # None et prompts None = tous
    repetitions: int = Field(1, ge=1, le=50)
    num_ctx: int | None = Field(None, ge=512, le=1_048_576)  # None = valeur de config/models.yaml
    num_thread: int | None = Field(None, ge=1, le=256)  # None = choix d'Ollama
    judge: str | None = None  # AI judge id (config/judge.yaml) ; None = no AI judge


@router.post("/api/campaigns")
async def create_campaign(c: CampaignIn):
    all_prompts = load_prompts(settings)["prompts"]
    if c.prompts:
        ids = c.prompts
    elif c.domains:
        ids = [p["id"] for p in all_prompts if p["domain"] in c.domains]
    else:
        ids = [p["id"] for p in all_prompts]
    try:
        cid = manager.create(c.name, c.models, c.harnesses, ids, c.repetitions, c.num_ctx, c.num_thread, c.judge)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    try:
        mach = await asyncio.to_thread(current_machine)
        db.execute("UPDATE campaigns SET machine_json=? WHERE id=?", (json.dumps(mach, ensure_ascii=False), cid))
    except Exception:  # la description de la machine ne doit jamais empêcher une campagne
        pass
    manager.start(cid)
    return {"id": cid}


def _campaign_summary(row: dict, jctx: dict | None = None, pset: dict | None = None) -> dict:
    counts = db.query("SELECT status, COUNT(*) AS n FROM runs WHERE campaign_id=? GROUP BY status", (row["id"],))
    mj = row.get("machine_json")
    row = {k: v for k, v in row.items() if k not in ("config_json", "machine_json")}
    row["machine"] = machine_info.label(json.loads(mj)) if mj else None
    row["config"] = json.loads(db.one("SELECT config_json FROM campaigns WHERE id=?", (row["id"],))["config_json"])
    row["counts"] = {c["status"]: c["n"] for c in counts}
    # False = a prompt of the campaign changed since (or was removed): archived automatically in History
    row["prompts_current"] = campaign_current(pset or load_prompts(settings), row)
    row["stale_runs"] = db.one(f"SELECT COUNT(*) AS n FROM runs WHERE campaign_id=? AND {STALE_HARNESS_SQL}", (row["id"],))["n"]
    row["total"] = sum(row["counts"].values())
    chk = db.one("SELECT SUM(passed = 1) AS passed, SUM(passed IS NOT NULL) AS checked FROM runs WHERE campaign_id=?", (row["id"],))
    row["passed"], row["checked"] = chk["passed"] or 0, chk["checked"] or 0  # same fields as /api/team (History page)
    # AI judge phase (after the runs): progress bars and "running" labels must include it.
    row["judge"] = manager.judge_status(row["id"], row["config"], jctx) if row["config"].get("judge") else None
    return row


@router.get("/api/campaigns")
def list_campaigns():
    rows = db.query("SELECT * FROM campaigns ORDER BY id DESC")
    jctx = manager.judge_context() if any('"judge": "' in (r["config_json"] or "") for r in rows) else None
    pset = load_prompts(settings)
    return [_campaign_summary(r, jctx, pset) for r in rows]


@router.get("/api/campaigns/{cid}")
def get_campaign(cid: int):
    row = db.one("SELECT * FROM campaigns WHERE id=?", (cid,))
    if not row:
        raise HTTPException(404, "campagne inconnue")
    return _campaign_summary(row)


@router.get("/api/durations")
def durations():
    """Durée moyenne réelle des runs réussis sur cette machine, par modèle × harnais × prompt."""
    return manager.durations()


@router.get("/api/campaigns/{cid}/responses")
def campaign_responses(cid: int):
    """Toutes les réponses d'une campagne (texte complet, contrôles, erreur), triées par prompt, modèle, harnais."""
    if not db.one("SELECT 1 FROM campaigns WHERE id=?", (cid,)):
        raise HTTPException(404, "campagne inconnue")
    rows = db.query("SELECT id, model, harness, prompt_id, domain, repetition, status, passed, latency_s, tokens_in, "
                    "tokens_out, tokens_estimated, finish_reason, num_ctx, response, error, checks_json, files_json FROM runs WHERE campaign_id=? "
                    "ORDER BY prompt_id, model, harness, repetition", (cid,))
    for r in rows:
        r["checks"] = json.loads(r.pop("checks_json") or "[]")
        r["files"] = parse_files(r.pop("files_json"))
        r["judgments"] = [dict(g, current=g["criteria_version"] == criteria_version(settings))
                          for g in shared_judgments(db, settings, r["id"])]
    return rows


@router.delete("/api/campaigns/{cid}")
def delete_campaign(cid: int):
    """Supprime une campagne et tous ses runs (définitif). Refusé pendant qu'elle tourne."""
    if not db.one("SELECT 1 FROM campaigns WHERE id=?", (cid,)):
        raise HTTPException(404, "campagne inconnue")
    if cid in manager.tasks:
        raise HTTPException(409, "la campagne est en cours : arrêtez-la avant de la supprimer")
    db.execute("DELETE FROM runs WHERE campaign_id=?", (cid,))
    db.execute("DELETE FROM campaigns WHERE id=?", (cid,))
    return {"ok": True, "deleted": cid}


@router.post("/api/campaigns/{cid}/share")
async def share_one(cid: int):
    """Partage (ou repartage) une campagne à la main : utile après une erreur de push ou pour une campagne arrêtée."""
    row = db.one("SELECT status FROM campaigns WHERE id=?", (cid,))
    if not row:
        raise HTTPException(404, "campagne inconnue")
    if cid in manager.tasks:
        raise HTTPException(409, "la campagne est en cours : elle sera partagée automatiquement à la fin")
    res = await share_campaign(cid, row["status"], manual=True)
    if res["status"] != "ok":
        raise HTTPException(502 if res["status"] == "erreur" else 400, res["error"])
    return res


@router.get("/api/campaigns/{cid}/live")
def campaign_live(cid: int):
    """Suivi en direct : phase et tokens de chaque run en cours, estimation du temps restant."""
    if not db.one("SELECT 1 FROM campaigns WHERE id=?", (cid,)):
        raise HTTPException(404, "campagne inconnue")
    return manager.live_status(cid)


@router.post("/api/campaigns/{cid}/retry")
async def retry_campaign(cid: int):
    """Relance, dans la même campagne, les essais en erreur ou arrêtés (les essais réussis sont gardés). À la fin, la
    campagne est de nouveau partagée avec l'équipe, dans le même fichier."""
    if not db.one("SELECT 1 FROM campaigns WHERE id=?", (cid,)):
        raise HTTPException(404, "campagne inconnue")
    if cid in manager.tasks:
        raise HTTPException(409, "la campagne est encore en cours : attendre la fin avant de relancer ses erreurs")
    n = db.one("SELECT COUNT(*) AS n FROM runs WHERE campaign_id=? AND status IN ('error','cancelled')", (cid,))["n"]
    if not n:
        raise HTTPException(400, "aucun essai en erreur ou arrêté dans cette campagne")
    db.execute("UPDATE runs SET status='pending', error=NULL, attempts=0, started_at=NULL, ended_at=NULL "
               "WHERE campaign_id=? AND status IN ('error','cancelled')", (cid,))
    db.execute("UPDATE campaigns SET status='running', finished_at=NULL WHERE id=?", (cid,))
    manager.cancelled.discard(cid)
    manager.start(cid)
    return {"ok": True, "retried": n}


@router.post("/api/campaigns/{cid}/judge")
async def resume_judge(cid: int):
    """Runs the campaign's AI judge again on the answers it has not graded yet (app closed during the judge phase,
    judge errors). Answers already graded are kept. The campaign shows as running meanwhile ("Stop" stops the
    judge) and is shared again with the team at the end."""
    row = db.one("SELECT config_json FROM campaigns WHERE id=?", (cid,))
    if not row:
        raise HTTPException(404, "unknown campaign")
    if cid in manager.tasks:
        raise HTTPException(409, "the campaign is still running: its AI judge will grade the answers at the end")
    jid = json.loads(row["config_json"] or "{}").get("judge")
    if not jid:
        raise HTTPException(400, "this campaign was launched without an AI judge")
    judge = get_judge(settings, jid)
    if not judge:
        raise HTTPException(400, f"AI judge {jid} is no longer in config/judge.yaml")
    if why := judge_ready(judge):
        raise HTTPException(400, why)
    n = len(manager.to_judge(cid, jid))
    if not n:
        raise HTTPException(400, "every answer of this campaign is already graded")
    db.execute("UPDATE campaigns SET status='running', finished_at=NULL WHERE id=?", (cid,))
    manager.cancelled.discard(cid)
    manager.start(cid)  # no run pending: goes straight to the AI judge phase
    return {"ok": True, "to_judge": n}


@router.post("/api/campaigns/{cid}/cancel")
def cancel_campaign(cid: int):
    if not db.one("SELECT 1 FROM campaigns WHERE id=?", (cid,)):
        raise HTTPException(404, "campagne inconnue")
    manager.cancel(cid)
    return {"ok": True}
