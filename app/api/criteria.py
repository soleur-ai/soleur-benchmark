"""Comparison criteria (shared with the team) and manual reviews (Compare tab)."""
from __future__ import annotations

import asyncio
import itertools
import json
import os
import re
from pathlib import Path

import yaml
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..config import load_prompts
from ..share import REVIEWS_SUBDIR, ShareError, pc_name, reviews_filename
from ..state import db, now, reviewer, settings, share
from .common import one_per_writer

router = APIRouter()


# ---------- Critères de comparaison et avis manuels (onglet Comparer) ----------
CRITERIA_MEASURES = {"controles", "complete", "vitesse", "duree", "surcout", "modele", "manuel", "aucune"}




CRITERIA_FIELDS = ("id", "label", "description", "mesure", "min", "max", "unite", "pour", "valide", "note",
                   "modifie")


def _yq(v) -> str:
    """Valeur YAML sur une ligne (chaîne échappée si besoin, liste en [a, b])."""
    return yaml.safe_dump(v, allow_unicode=True, default_flow_style=True, width=10_000).strip().removesuffix("...").strip()


def _slug_id(label: str, taken: set[str]) -> str:
    import unicodedata
    base = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:40] or "critere"
    out, i = base, 2
    while out in taken:
        out, i = f"{base}-{i}", i + 1
    taken.add(out)
    return out


def _clean_criterion(c, taken: set[str]) -> dict:
    """Critère reçu de l'interface : champs connus seulement, types vérifiés. L'identifiant d'un critère existant ne
    change jamais (les avis de l'équipe y sont rattachés) ; un nouveau critère en reçoit un tiré de son libellé."""
    if not isinstance(c, dict):
        raise HTTPException(400, "critère mal formé")
    label = str(c.get("label") or "").strip()
    if not 0 < len(label) <= 200:
        raise HTTPException(400, "chaque critère doit avoir un libellé (200 caractères au plus)")
    cid = str(c.get("id") or "").strip()
    if cid and (not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,59}", cid) or cid in taken):
        raise HTTPException(400, f"identifiant de critère invalide ou en double : {cid}")
    if cid:
        taken.add(cid)
    out = {"id": cid or _slug_id(label, taken), "label": label}
    for k, n in (("description", 1500), ("note", 500), ("unite", 20)):
        v = str(c.get(k) or "").strip()
        if len(v) > n:
            raise HTTPException(400, f"« {k} » trop long ({n} caractères au plus)")
        if v:
            out[k] = v
    mesure = c.get("mesure") or "aucune"
    if mesure not in CRITERIA_MEASURES:
        raise HTTPException(400, f"mesure inconnue : {mesure}")
    out["mesure"] = mesure
    for k in ("min", "max"):
        v = c.get(k)
        if v not in (None, ""):
            try:
                out[k] = float(v) if float(v) != int(float(v)) else int(float(v))
            except (TypeError, ValueError):
                raise HTTPException(400, f"seuil « {k} » : un nombre est attendu") from None
    pour = [p for p in ("modele", "harnais") if p in (c.get("pour") or [])]
    if pour:
        out["pour"] = pour
    if c.get("valide") is True:
        out["valide"] = True
    m = c.get("modifie")
    if isinstance(m, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT[\d:+.Z-]{2,30}", m):
        out["modifie"] = m  # date de la dernière modification du sens du critère
    return out


def _criteria_yaml(cfg: dict, header: str) -> str:
    def block(items: list[dict], indent: str) -> list[str]:
        lines = []
        for c in items:
            keys = [k for k in CRITERIA_FIELDS if k in c]
            for i, k in enumerate(keys):
                lines.append(f"{indent}{'- ' if i == 0 else '  '}{k}: {_yq(c[k])}")
        return lines or [f"{indent}[]"]
    out = [header.rstrip("\n"), "", "communs:", *block(cfg["communs"], "  "), "", "harnais:", *block(cfg["harnais"], "  "),
           "", "departements:"]
    for d, dep in cfg["departements"].items():
        out += [f"  {d}:", f"    label: {_yq(dep['label'])}", "    criteres:", *block(dep["criteres"], "      ")]
    return "\n".join(out) + "\n"


class CriteriaIn(BaseModel):
    communs: list = []
    harnais: list = []
    departements: dict = {}


# Critères partagés avec l'équipe : chaque enregistrement est poussé sur la branche `resultats` (un fichier par
# personne et par PC, jamais de conflit) ; la version la plus récente, d'où qu'elle vienne, est celle de tout le monde.
CRITERIA_SUBDIR = "criteres"
CRITERIA_TRACKED = ("label", "description", "mesure", "min", "max", "unite")  # changent le sens d'un critère
crit_share_state: dict = {"status": None, "error": None, "at": None}
_crit_task: asyncio.Task | None = None


def _iter_criteria(cfg: dict):
    yield from cfg.get("communs") or []
    yield from cfg.get("harnais") or []
    for dep in (cfg.get("departements") or {}).values():
        yield from (dep or {}).get("criteres") or []


def _clean_cfg(body: dict) -> dict:
    """Critères vérifiés champ par champ (interface, fichier du dépôt ou fichier d'un autre PC)."""
    taken: set[str] = set()
    domains = {p["domain"] for p in load_prompts(settings)["prompts"]}
    deps = {}
    for d, dep in (body.get("departements") or {}).items():
        if d not in domains or not isinstance(dep, dict):
            raise HTTPException(400, f"département inconnu : {d}")
        deps[d] = {"label": str(dep.get("label") or d)[:80],
                   "criteres": [_clean_criterion(c, taken) for c in dep.get("criteres") or []]}
    return {"communs": [_clean_criterion(c, taken) for c in body.get("communs") or []],
            "harnais": [_clean_criterion(c, taken) for c in body.get("harnais") or []], "departements": deps}


def _saved_meta_path() -> Path:
    return settings.data_dir / "criteria_saved.json"


def _effective_criteria() -> tuple[dict, dict]:
    """(critères, source) : la version enregistrée le plus récemment, sur ce PC ou par un autre membre de l'équipe.
    Sans aucun enregistrement : config/criteria.yaml tel qu'il est dans le dépôt."""
    try:
        local = yaml.safe_load((settings.config_dir / "criteria.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        raise HTTPException(500, f"config/criteria.yaml illisible : {e}") from None
    for c in _iter_criteria(local):
        if c.get("mesure") not in CRITERIA_MEASURES:
            c["mesure"] = "aucune"
    try:
        meta = json.loads(_saved_meta_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    cfg = local
    src = {"origin": "local" if meta.get("saved_at") else "depot", "author": meta.get("author"), "pc": meta.get("pc"),
           "saved_at": meta.get("saved_at"), "mine": True}
    best = meta.get("saved_at") or ""
    for fl in share.files(CRITERIA_SUBDIR):
        at = fl.get("saved_at")
        if not (isinstance(at, str) and isinstance(fl.get("criteria"), dict) and at > best):
            continue
        try:
            cfg = _clean_cfg(fl["criteria"])
        except HTTPException:
            continue  # fichier abîmé ou d'une autre version : ignoré
        best = at
        src = {"origin": "equipe", "author": str(fl.get("author") or "?")[:80], "pc": str(fl.get("pc") or "?")[:80],
               "saved_at": at[:40], "mine": (fl.get("author"), fl.get("pc")) == (reviewer(), pc_name())}
    return cfg, src


@router.get("/api/criteria")
def criteria():
    """Critères en vigueur (les plus récents de l'équipe) + contrôles automatiques de chaque prompt du benchmark."""
    cfg, src = _effective_criteria()
    p = load_prompts(settings)
    return {**cfg, "source": src, "share": {**crit_share_state, "available": share.available()},
            "prompts": [{"id": x["id"], "domain": x["domain"], "title": x.get("title", x["id"]),
                         "checks": x.get("checks") or [], "harness_checks": x.get("harness_checks")}
                        for x in p["prompts"]]}


async def share_criteria(payload: dict, delay: float = 2) -> None:
    if delay:
        await asyncio.sleep(delay)  # plusieurs modifications rapprochées = un seul envoi
    why = share.available()
    if why:
        crit_share_state.update(status="non partagé", error=why, at=now())
        return
    crit_share_state.update(status="en cours", error=None)
    try:
        await asyncio.to_thread(share.publish, reviews_filename(payload["author"], payload["pc"]), payload,
                                CRITERIA_SUBDIR, f"Critères modifiés : {payload['author']} ({payload['pc']})")
        crit_share_state.update(status="ok", error=None, at=now())
    except ShareError as e:
        crit_share_state.update(status="erreur", error=str(e), at=now())


@router.post("/api/criteria")
async def save_criteria(body: CriteriaIn):
    """Enregistre les critères modifiés dans l'onglet Comparer : config/criteria.yaml de ce PC (commentaires d'en-tête
    gardés) et envoi à toute l'équipe. Un critère dont le sens change (libellé, explication, mesure, seuil) prend la
    date du jour (« modifie ») : les avis donnés avant sont signalés « sur l'ancienne version »."""
    global _crit_task
    prev_cfg, _ = _effective_criteria()
    prev = {c["id"]: c for c in _iter_criteria(prev_cfg) if c.get("id")}
    cfg = _clean_cfg(body.model_dump())
    saved_at = now()
    for c in _iter_criteria(cfg):
        p = prev.get(c["id"])
        c.pop("modifie", None)
        if p and any(c.get(k) != p.get(k) for k in CRITERIA_TRACKED):
            c["modifie"] = saved_at
        elif p and p.get("modifie"):
            c["modifie"] = p["modifie"]
    path = settings.config_dir / "criteria.yaml"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        text = ""
    header = "\n".join(itertools.takewhile(lambda x: x.startswith("#") or not x.strip(), text.splitlines()))
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(_criteria_yaml(cfg, header or "# Critères de comparaison (onglet Comparer)."), encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    who, pc = reviewer(), pc_name()
    _saved_meta_path().write_text(json.dumps({"saved_at": saved_at, "author": who, "pc": pc}), encoding="utf-8")
    if _crit_task and not _crit_task.done():
        _crit_task.cancel()
    _crit_task = asyncio.create_task(share_criteria({"format": 1, "author": who, "pc": pc, "saved_at": saved_at, "criteria": cfg}))
    return criteria()


VERDICTS = {"ok", "ko", "doute"}
REVIEW_KEY = ("prompt_id", "model", "harness", "pc", "criterion")
review_state: dict = {"status": None, "error": None, "at": None}
_review_task: asyncio.Task | None = None


class ReviewIn(BaseModel):
    prompt_id: str = Field(min_length=1, max_length=120)
    model: str = Field(min_length=1, max_length=300)
    harness: str = Field(min_length=1, max_length=120)
    pc: str = Field(min_length=1, max_length=120)
    criterion: str = Field(min_length=1, max_length=120)
    verdict: str | None = None  # ok | ko | doute ; None = commentaire seul
    comment: str = Field("", max_length=2000)


def _own_reviews() -> list[dict]:
    return db.query("SELECT * FROM reviews ORDER BY prompt_id, model, harness, pc, criterion")


def _clean_review(r) -> dict | None:
    """Avis lu dans un fichier d'un autre PC : seulement du texte court, verdict connu, sinon ignoré."""
    if not isinstance(r, dict) or not all(isinstance(r.get(k), str) and 0 < len(r[k]) <= 300 for k in REVIEW_KEY):
        return None
    v = r.get("verdict") if r.get("verdict") in VERDICTS else None
    c = r.get("comment") if isinstance(r.get("comment"), str) else ""
    if v is None and not c.strip():
        return None
    at = r.get("updated_at") if isinstance(r.get("updated_at"), str) else ""
    return {**{k: r[k] for k in REVIEW_KEY}, "verdict": v, "comment": c[:2000], "updated_at": at[:40]}


def _publish_reviews() -> str:
    me, pc = reviewer(), pc_name()
    revs = _own_reviews()  # pas d'horodatage global : fichier identique = pas de commit inutile
    payload = {"format": 1, "author": me, "pc": pc, "reviews": revs}
    return share.publish(reviews_filename(me, pc), payload, subdir=REVIEWS_SUBDIR,
                         message=f"Avis sur les critères : {me} ({pc})")


async def share_reviews(delay: float = 0) -> None:
    """Pousse le fichier d'avis de ce PC sur la branche resultats (après un court délai : plusieurs clics = un envoi)."""
    if delay:
        await asyncio.sleep(delay)
    why = share.available()
    if why:
        review_state.update(status="non partagé", error=why, at=now())
        return
    review_state.update(status="en cours", error=None)
    try:
        await asyncio.to_thread(_publish_reviews)
        review_state.update(status="ok", error=None, at=now())
    except ShareError as e:
        review_state.update(status="erreur", error=str(e), at=now())


@router.get("/api/reviews")
def list_reviews(prompt_id: str | None = None):
    """Avis de toute l'équipe : ceux de ce PC (base locale, toujours à jour) + ceux des autres (fichiers récupérés)."""
    me, pc = reviewer(), pc_name()
    out = [{**r, "author": me, "author_pc": pc, "mine": True} for r in _own_reviews()]
    for fl in share.files(REVIEWS_SUBDIR):
        who, fpc = str(fl.get("author") or fl.get("pc") or "?")[:80], str(fl.get("pc") or "?")[:80]
        if who == me and fpc == pc:
            continue  # notre propre fichier : la base locale fait foi
        for r in fl.get("reviews") or []:
            c = _clean_review(r)
            if c:
                out.append({**c, "author": who, "author_pc": fpc, "mine": False})
    out = one_per_writer(out, REVIEW_KEY)
    if prompt_id:
        out = [r for r in out if r["prompt_id"] == prompt_id]
    return {"me": me, "pc": pc, "share": {**review_state, "available": share.available()}, "reviews": out}


@router.post("/api/reviews")
async def save_review(body: ReviewIn):
    """Enregistre (ou efface, si ni verdict ni commentaire) l'avis de ce PC, puis l'envoie à l'équipe en fond."""
    global _review_task
    if body.verdict is not None and body.verdict not in VERDICTS:
        raise HTTPException(400, "verdict inconnu (ok, ko ou doute)")
    key = tuple(getattr(body, k) for k in REVIEW_KEY)
    if body.verdict is None and not body.comment.strip():
        db.execute("DELETE FROM reviews WHERE prompt_id=? AND model=? AND harness=? AND pc=? AND criterion=?", key)
    else:
        db.execute("INSERT INTO reviews (prompt_id, model, harness, pc, criterion, verdict, comment, updated_at) "
                   "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(prompt_id, model, harness, pc, criterion) DO UPDATE SET "
                   "verdict=excluded.verdict, comment=excluded.comment, updated_at=excluded.updated_at",
                   (*key, body.verdict, body.comment.strip(), now()))
    if _review_task and not _review_task.done():
        _review_task.cancel()
    _review_task = asyncio.create_task(share_reviews(delay=3))
    return list_reviews(body.prompt_id)
