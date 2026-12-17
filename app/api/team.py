"""Team sharing through GitHub (branch `resultats`): send a campaign, fetch the others', team list."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, HTTPException

from .. import machine as machine_info
from ..config import campaign_current, load_prompts
from ..judge import shared_judgments
from ..share import HELP, ShareError, author, filename_for, pc_name, scrub_home, scrub_payload_secrets
from ..state import (
    REPO,
    current_machine,
    db,
    machine_cache,
    manager,
    now,
    settings,
    share,
    team_state,
)
from .common import clean_run, parse_files, stale_harness
from .criteria import review_state, share_reviews
from .notes import note_state, share_notes

router = APIRouter()


def _share_payload(cid: int) -> dict:
    c = db.one("SELECT * FROM campaigns WHERE id=?", (cid,))
    runs = db.query("SELECT * FROM runs WHERE campaign_id=? AND status='success' ORDER BY id", (cid,))
    for r in runs:
        r["checks"] = json.loads(r.pop("checks_json") or "[]")
        r["files"] = parse_files(r.pop("files_json", None))
        r.pop("campaign_id", None)
        # AI judge grades (campaign judged at the end, or answer judged from its window): seen by the whole team.
        r["judgments"] = shared_judgments(db, settings, r["id"])
    # Machine relevée au lancement ; campagnes d'avant cette fonction : machine actuelle de ce PC.
    mach = json.loads(c["machine_json"]) if c.get("machine_json") else (machine_cache or current_machine())
    try:
        commit = share._git("rev-parse", "--short", "HEAD", cwd=REPO)
    except ShareError:
        commit = None
    # Essais en échec : partagés à part (clé « failures », ignorée par les anciennes versions de l'app), sans réponse,
    # pour que le taux d'échec et ses causes soient visibles par toute l'équipe.
    # Their tokens and cost too (Usage tab): a failed run also burns tokens, and money with a paid model.
    failures = [{k: f[k] for k in ("model", "harness", "prompt_id", "domain", "repetition", "num_ctx", "attempts",
                                   "tokens_in", "tokens_out", "cost_usd")}
                | {"error": (f["error"] or "")[-1500:]}
                for f in db.query("SELECT * FROM runs WHERE campaign_id=? AND status='error' ORDER BY id", (cid,))]
    # Home folder -> "~", then any API key value a harness printed -> "[redacted key]" (the file is public).
    return scrub_payload_secrets(scrub_home({"format": 1, "pc": pc_name(), "author": author(), "app_commit": commit, "machine": mach,
            "campaign": {k: c[k] for k in ("id", "name", "created_at", "finished_at", "status", "prompts_version")}
                        | {"config": json.loads(c["config_json"])},
            "runs": runs, "failures": failures}))


async def share_campaign(cid: int, status: str, manual: bool = False) -> dict:
    """Pousse les essais réussis d'une campagne sur la branche `resultats`. Automatique à la fin d'une campagne
    terminée ; manuel (bouton) pour une campagne arrêtée, ancienne, ou après une erreur de push."""

    def mark(st, f=None, err=None):
        db.execute("UPDATE campaigns SET share_status=?, share_file=?, share_error=? WHERE id=?", (st, f, err, cid))
        return {"status": st, "file": f, "error": err}

    why = share.available()
    if why:
        return mark("non partagé", err=why)
    if status != "done" and not manual:
        return mark("non partagé", err="campagne arrêtée avant la fin (bouton « Partager » pour l'envoyer quand même)")
    n = db.one("SELECT COUNT(*) AS n FROM runs WHERE campaign_id=? AND status='success'", (cid,))["n"]
    if not n:
        return mark("non partagé", err="aucun essai réussi")
    mark("en cours")
    payload = _share_payload(cid)
    try:
        # Campagne déjà partagée (essais en erreur relancés depuis) : même fichier, pour ne jamais compter deux fois.
        prev = db.one("SELECT share_file FROM campaigns WHERE id=?", (cid,))["share_file"]
        name = Path(prev).name if prev else filename_for(payload["campaign"], payload["pc"])
        rel = await asyncio.to_thread(share.publish, name, payload)
    except ShareError as e:
        team_state["github"] = {"ok": False, "kind": e.kind, "message": str(e), "help": HELP.get(e.kind, HELP["other"]),
                                "at": now()}
        return mark("erreur", err=str(e))
    team_state["github"] = {"ok": True, "kind": None, "message": "connecté à GitHub, envoi possible", "help": [], "at": now()}
    return mark("ok", f=rel)


async def refresh_team(retry: bool = True) -> None:
    """Récupère les derniers résultats de l'équipe, vérifie la connexion GitHub, puis renvoie les campagnes
    restées en erreur (ex. PC connecté à GitHub après coup). Lancé au démarrage, par « Récupérer » et « Vérifier »."""
    if share.available() is not None or team_state["syncing"]:
        return
    team_state["syncing"] = True
    try:
        try:
            n = await asyncio.to_thread(share.sync)
            team_state["sync"] = {"ok": True, "at": now(), "files": n, "error": None}
        except ShareError as e:
            team_state["sync"] = {"ok": False, "at": now(), "files": len(share.files()), "error": str(e), "kind": e.kind}
        gh = await asyncio.to_thread(share.check)
        team_state["github"] = {**gh, "at": now()}
        if retry and gh["ok"]:
            for c in db.query("SELECT id, status FROM campaigns WHERE share_status='erreur'"):
                if c["id"] not in manager.tasks:
                    await share_campaign(c["id"], c["status"], manual=True)
            # Avis et notes pas encore partagés (erreur réseau, ou app relancée avant l'envoi) : renvoyés.
            if review_state["status"] in ("erreur", None) and db.one("SELECT COUNT(*) AS n FROM reviews")["n"]:
                await share_reviews()
            if note_state["status"] in ("erreur", None) and db.one("SELECT COUNT(*) AS n FROM notes")["n"]:
                await share_notes()
    finally:
        team_state["syncing"] = False


def _unshared() -> list[dict]:
    """Campagnes terminées de ce PC, avec au moins un essai réussi, pas encore partagées (ex. faites avant le partage)."""
    return [c for c in db.query(
        "SELECT c.id, c.status FROM campaigns c WHERE c.status='done' AND COALESCE(c.share_status,'') NOT IN ('ok','en cours') "
        "AND EXISTS (SELECT 1 FROM runs r WHERE r.campaign_id=c.id AND r.status='success') ORDER BY c.id")
        if c["id"] not in manager.tasks]


@router.post("/api/team/share-all")
async def share_all():
    """Envoie d'un coup toutes les campagnes terminées pas encore partagées. S'arrête à la première erreur de
    connexion (inutile d'essayer les suivantes) et dit combien sont parties."""
    if share.available():
        raise HTTPException(400, share.available())
    sent, todo = 0, _unshared()
    for c in todo:
        res = await share_campaign(c["id"], c["status"], manual=True)
        if res["status"] == "ok":
            sent += 1
        elif res["status"] == "erreur":
            raise HTTPException(502, f"{sent}/{len(todo)} envoyée(s), puis erreur : {res['error']}")
    return {"ok": True, "sent": sent, "total": len(todo)}


@router.get("/api/team")
def team():
    """Campagnes partagées par toute l'équipe (fichiers de la branche `resultats` déjà récupérés)."""
    camps, pset = [], load_prompts(settings)
    for fl in share.files():
        camp = fl.get("campaign") if isinstance(fl.get("campaign"), dict) else {}
        runs = [clean_run(r) for r in fl.get("runs") or [] if isinstance(r, dict)]
        camps.append({"file": fl["file"], "pc": str(fl.get("pc") or "?"), "author": fl.get("author"),
                      "machine": machine_info.label(fl.get("machine")) if isinstance(fl.get("machine"), dict) else None,
                      **{k: camp.get(k) for k in ("name", "created_at", "finished_at", "prompts_version")},
                      "config": camp.get("config") if isinstance(camp.get("config"), dict) else {},
                      "prompts_current": campaign_current(pset, camp),
                      "success": len(runs), "passed": sum(1 for r in runs if r["passed"] == 1),
                      "stale_runs": sum(1 for r in runs if stale_harness(r)),
                      "checked": sum(1 for r in runs if r["passed"] is not None)})
    camps.sort(key=lambda c: str(c.get("finished_at") or c.get("created_at") or ""), reverse=True)
    return {"available": share.available(), "pc": pc_name(), "campaigns": camps, **team_state,
            "unshared": len(_unshared())}


@router.get("/api/team/{file}")
def team_file(file: str):
    """Toutes les réponses d'un fichier partagé."""
    fl = next((x for x in share.files() if x["file"] == file), None)
    if not fl:
        raise HTTPException(404, "fichier partagé inconnu (cliquer sur « Récupérer »)")
    return {**fl, "runs": [clean_run(r) for r in fl.get("runs", []) if isinstance(r, dict)]}


@router.post("/api/team/sync")
async def team_sync():
    """Récupère les campagnes poussées par les autres PC, revérifie GitHub et renvoie les campagnes en erreur."""
    if share.available():
        raise HTTPException(400, share.available())
    await refresh_team()
    st = team_state["sync"] or {}
    if not st.get("ok"):
        raise HTTPException(502, st.get("error") or "récupération impossible")
    return {"ok": True, "files": st["files"], "github": team_state["github"]}
