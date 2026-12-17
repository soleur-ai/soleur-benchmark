"""Modèles en ligne (API payante, ex. Scaleway) : recherche dans le catalogue (config/cloud-catalog.yaml) et dans
la liste en direct du fournisseur, ajout/retrait des modèles choisis (data/cloud-models.json, propre au PC)."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .config import Settings, _load_yaml

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$")
# Modèles de la liste en direct qui ne sont pas des modèles de chat.
_NOT_CHAT = re.compile(r"embed|whisper|bge|sentence|rerank|tts", re.I)
_live_cache: dict[str, tuple[float, list[str] | None, str | None]] = {}


def providers(s: Settings) -> list[dict]:
    path = s.config_dir / "cloud-catalog.yaml"
    return _load_yaml(path).get("providers", []) if path.exists() else []


def known_prices(s: Settings) -> dict[str, tuple[float, float]]:
    """Model id -> ($ per Mtok in, $ per Mtok out) for every catalog model whose price is published.
    Used to fill in the cost of past answers made while the price was still unknown (stored cost 0 or empty)."""
    out = {}
    for p in providers(s):
        rate = float(p.get("eur_to_usd", 1))
        for m in p.get("models") or []:
            if m.get("in_eur") is not None and m.get("out_eur") is not None:
                out[m["id"]] = (_usd(m["in_eur"], rate), _usd(m["out_eur"], rate))
    return out


def _key(p: dict) -> str:
    return os.environ.get(p.get("key_env", ""), "").strip()


def _usd(eur, rate: float) -> float:
    return round(float(eur) * rate, 4) if eur is not None else 0


def to_model(p: dict, entry: dict) -> dict:
    """Entrée du catalogue (ou id trouvé en direct) -> modèle au format de config/models.yaml."""
    rate = float(p.get("eur_to_usd", 1))
    known = entry.get("in_eur") is not None
    return {"id": entry["id"], "label": f"{entry.get('label') or entry['id']} ({p['label']})", "provider": p["label"],
            "requires_env": p["key_env"], "api": "openai", "base_url": p["base_url"],
            "api_key": _key(p), "max_tokens": entry.get("max_tokens") or p.get("max_tokens"),
            **({"reasoning_effort": entry["reasoning_effort"]} if entry.get("reasoning_effort") else {}),
            "price_in_per_mtok": _usd(entry.get("in_eur"), rate), "price_out_per_mtok": _usd(entry.get("out_eur"), rate),
            "price_unknown": not known, "user_added": True}


def _store(s: Settings) -> Path:
    return s.data_dir / "cloud-models.json"


def added(s: Settings) -> list[dict]:
    try:
        items = json.loads(_store(s).read_text(encoding="utf-8"))
        return [i for i in items if isinstance(i, dict) and _ID.match(str(i.get("id", "")))]
    except (OSError, ValueError):
        return []


def _save(s: Settings, items: list[dict]) -> None:
    s.data_dir.mkdir(parents=True, exist_ok=True)
    tmp = _store(s).with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_store(s))


def user_models(s: Settings) -> list[dict]:
    """Modèles ajoutés par la recherche, avec la clé lue dans l'environnement (jamais écrite sur disque)."""
    out = []
    provs = {p["id"]: p for p in providers(s)}
    for item in added(s):
        p = provs.get(item.get("provider"))
        if not p:
            continue
        entry = next((m for m in p.get("models") or [] if m["id"] == item["id"]), {"id": item["id"]})
        out.append(to_model(p, entry))
    return out


def live_ids(p: dict, ttl: float = 600) -> tuple[list[str] | None, str | None]:
    """Liste en direct du fournisseur (GET {base_url}/models). (None, raison) si pas de clé ou erreur."""
    key = _key(p)
    if not key:
        return None, "pas de clé"
    hit = _live_cache.get(p["id"])
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1], hit[2]
    ids, err = None, None
    try:
        r = httpx.get(p["base_url"].rstrip("/") + "/models", headers={"Authorization": f"Bearer {key}"}, timeout=10)
        if r.status_code == 200:
            ids = sorted({str(m.get("id")) for m in r.json().get("data", []) if isinstance(m, dict)
                          and _ID.match(str(m.get("id", ""))) and not _NOT_CHAT.search(str(m.get("id")))})
        else:
            err = {401: "clé refusée (401)", 403: "accès refusé (403) : droits de la clé ?"}.get(r.status_code,
                                                                                               f"erreur {r.status_code}")
    except (httpx.HTTPError, ValueError, AttributeError) as e:
        err = f"{p['label']} injoignable ({type(e).__name__})"
    _live_cache[p["id"]] = (time.monotonic(), ids, err)
    return ids, err


class CloudIn(BaseModel):
    provider: str = "scaleway"
    id: str


def make_router(s: Settings, configured_ids, busy=lambda: False) -> APIRouter:
    """`configured_ids()` : ids des modèles déjà dans config/models.yaml (non retirables)."""
    router = APIRouter()

    @router.get("/api/cloud/search")
    def search(q: str = ""):
        words = q.lower().split()
        mine = {(i["provider"], i["id"]) for i in added(s)}
        base = set(configured_ids())
        out = []
        status = []
        for p in providers(s):
            ids, err = live_ids(p)
            status.append({"provider": p["label"], "key": bool(_key(p)), "live": ids is not None, "error": err,
                           "key_env": p.get("key_env")})
            cat = {m["id"]: m for m in p.get("models") or []}
            for mid in list(cat) + [i for i in ids or [] if i not in cat]:
                e = cat.get(mid, {"id": mid})
                text = f"{mid} {e.get('label', '')}".lower()
                if words and not all(w in text for w in words):
                    continue
                out.append({"provider": p["id"], "provider_label": p["label"], "id": mid, "label": e.get("label") or mid,
                            "ctx": e.get("ctx"), "in_eur": e.get("in_eur"), "out_eur": e.get("out_eur"),
                            "in_catalog": mid in cat, "live": None if ids is None else mid in ids,
                            "added": (p["id"], mid) in mine or mid in base, "default": mid in base})
        return {"providers": status, "items": out[:60], "total": len(out)}

    @router.post("/api/cloud/add")
    def add(body: CloudIn):
        p = next((x for x in providers(s) if x["id"] == body.provider), None)
        if p is None or not _ID.match(body.id):
            raise HTTPException(400, "fournisseur ou identifiant de modèle invalide")
        ids, _ = live_ids(p)
        if body.id not in {m["id"] for m in p.get("models") or []} and body.id not in (ids or []):
            raise HTTPException(400, f"modèle inconnu chez {p['label']} : {body.id}")
        items = added(s)
        if not any(i["provider"] == p["id"] and i["id"] == body.id for i in items) and body.id not in configured_ids():
            _save(s, items + [{"provider": p["id"], "id": body.id}])
        return {"ok": True}

    @router.post("/api/cloud/remove")
    def remove(body: CloudIn):
        if busy():  # la campagne en cours relit la liste des modèles à chaque essai
            raise HTTPException(409, "une campagne est en cours : retirez ce modèle après la fin")
        _save(s, [i for i in added(s) if not (i["provider"] == body.provider and i["id"] == body.id)])
        return {"ok": True}

    return router
