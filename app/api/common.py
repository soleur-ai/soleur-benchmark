"""Helpers shared by several routers: cleaning a run for the interface, runs to redo."""
from __future__ import annotations

import json

from fastapi import APIRouter

from ..judge import clean_shared_judgments, criteria_version
from ..state import settings

router = APIRouter()


# Essais de harnais faits avant le correctif d'OpenCode (23/11/2026, d8f593f) : le harnais n'appelait pas le modèle
# choisi (autre modèle, dossier de l'app visible), d'où des tokens seulement estimés. Depuis, un tel essai est refusé.
# On les garde, signalés « à refaire ».
STALE_HARNESS_SQL = "harness != 'direct' AND tokens_estimated = 1 AND status = 'success'"


def stale_harness(r: dict) -> bool:
    return r.get("harness") not in (None, "direct") and bool(r.get("tokens_estimated"))


def one_per_writer(rows: list[dict], key: tuple[str, ...]) -> list[dict]:
    """Keep one row per writing PC and `key`: the same PC can have pushed several files under different author names
    (its PC name before the GitHub account was found, then the account), which would show every comment twice.
    Kept: this PC's own row, else the most recent one, else the one signed with a real name rather than the PC name."""
    best: dict[tuple, dict] = {}
    rank = lambda r: (bool(r.get("mine")), str(r.get("updated_at") or ""), r.get("author") != r.get("author_pc"))
    for r in rows:
        k = (r.get("author_pc"), *(r.get(f) for f in key))
        if k not in best or rank(r) > rank(best[k]):
            best[k] = r
    return list(best.values())


_NUMERIC = ("repetition", "num_ctx", "latency_s", "ttft_s", "tokens_in", "tokens_out", "tokens_estimated", "tokens_per_s",
            "passed", "gpu_pct", "vram_mb", "cost_usd", "attempts", "llm_calls", "cpu_pct", "gpu_util_pct", "vram_peak_mb",
            "ram_model_mb")


def parse_files(raw) -> dict:
    """Fichiers produits par un harnais, nettoyés : {"files": {chemin: texte}, "skipped": [texte]}. Accepte le JSON
    de la base ou l'objet d'un fichier partagé (abîmé ou piégé : tout ce qui n'est pas du texte est écarté)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    raw = raw if isinstance(raw, dict) else {}
    files = raw.get("files") if isinstance(raw.get("files"), dict) else {}
    skipped = raw.get("skipped") if isinstance(raw.get("skipped"), list) else []
    return {"files": {str(k): v for k, v in files.items() if isinstance(v, str)},
            "skipped": [x for x in skipped if isinstance(x, str)]}


def clean_run(r: dict) -> dict:
    """Un fichier partagé vient d'un autre PC : les champs numériques sont forcés en nombres (ou vides), pour qu'un
    fichier abîmé ou piégé ne puisse pas glisser du HTML dans l'interface."""
    out = dict(r)
    for k in _NUMERIC:
        v = out.get(k)
        if isinstance(v, bool):
            out[k] = int(v)
        elif not isinstance(v, (int, float)) or v != v:  # None, texte, NaN
            out[k] = None
    for k in ("model", "harness", "prompt_id", "domain", "status", "finish_reason", "response"):
        if out.get(k) is not None and not isinstance(out[k], str):
            out[k] = str(out[k])
    if not isinstance(out.get("checks"), list):
        out["checks"] = []
    out["files"] = parse_files(out.get("files"))
    out["judgments"] = clean_shared_judgments(out.get("judgments"), criteria_version(settings))
    return out
