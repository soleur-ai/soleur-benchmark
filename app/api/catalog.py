"""What New campaign offers: models, harnesses, prompts, presets."""
from __future__ import annotations

import os
import re

import yaml
from fastapi import APIRouter

from ..cloud import added, provider_map, providers
from ..config import is_installed, load_harnesses, load_models, load_prompts
from ..harness_install import find_bin
from ..state import settings
from .ollama import load_catalog, size_info

router = APIRouter()


def model_display(name: str) -> str:
    """Nom lisible d'un modèle. Les noms Ollama ordinaires (gemma4:e4b) le sont déjà ; ceux installés depuis Hugging
    Face sont un lien (hf.co/bartowski/EuroLLM-9B-Instruct-GGUF:Q4_K_M) : nom du catalogue (« EuroLLM 9B »), sinon le
    lien raccourci (« EuroLLM-9B-Instruct (Q4_K_M) »)."""
    if not name.startswith("hf.co/"):
        return name
    for f in load_catalog().get("models", []):
        for v in f.get("variants") or []:
            if v.get("pull") == name:
                return f"{f['family']} {v.get('params', '')}".strip()
    repo, _, quant = name.rsplit("/", 1)[-1].partition(":")
    repo = re.sub(r"[-_.]?gguf$", "", repo, flags=re.I)
    return f"{repo} ({quant})" if quant else repo


def model_labels() -> dict[str, str]:
    """Readable name of every configured model, hidden ones included: an online model is hidden on a PC without its
    API key, but a teammate's results and comments about it still need its name."""
    labels: dict[str, str] = {}
    for p in providers(settings):
        for m in p.get("models") or []:
            if isinstance(m, dict) and m.get("id") and m.get("label"):
                labels[str(m["id"])] = str(m["label"])
    for m in added(settings):  # snapshot of a model found in a live list (data/cloud-models.json)
        if m.get("label"):
            labels.setdefault(m["id"], m["label"])
    try:
        data = yaml.safe_load((settings.config_dir / "models.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        data = {}
    for m in data.get("models") or []:
        if isinstance(m, dict) and m.get("id") and m.get("label"):
            labels[str(m["id"])] = str(m["label"])
    return labels


def hidden_cloud() -> list[dict]:
    """Models added by search whose provider key is not in .env: load_models() hides them, so New campaign says how
    many there are and which key shows them (an Add without a key is never a silent dead end). The key test is
    load_models()'s own (the `requires_env` variable set and not blank), so the count matches what it hides."""
    out = []
    items = added(settings)
    for p in providers(settings):
        if not p.get("key_env") or os.environ.get(p["key_env"], "").strip():
            continue
        n = sum(1 for i in items if i["provider"] == p["id"])
        if n:
            out.append({"provider": str(p.get("label") or p["id"]), "provider_id": p["id"], "key_env": p["key_env"],
                        "count": n})
    return out


def _price(m: dict, k: str) -> float | None:
    """$ per million tokens of a cloud model, None for a local model or an unpublished price."""
    return m.get(k) if m.get("requires_env") and not m.get("price_unknown") else None


@router.get("/api/catalog")
def catalog():
    p = load_prompts(settings)
    try:
        pids = {m: pid for m, (pid, _) in provider_map(settings).items()}
    except Exception:  # noqa: BLE001 — a broken catalog must not break the page
        pids = {}
    return {
        "models": [{"id": m["id"], "label": model_display(m["id"]) if m.get("discovered") else m.get("label", m["id"]),
                    "discovered": bool(m.get("discovered")),
                    "installed": is_installed(m), "api": m.get("api", "openai"), **size_info(m),
                    "cloud": bool(m.get("requires_env")), "provider": m.get("provider"),
                    "provider_id": m.get("provider_id") or pids.get(m["id"]),
                    "user_added": bool(m.get("user_added")), "price_unknown": bool(m.get("price_unknown")),
                    "price_in": _price(m, "price_in_per_mtok"), "price_out": _price(m, "price_out_per_mtok"),
                    "num_ctx": int(m.get("num_ctx", 8192)) if m.get("api") == "ollama" else None}
                   for m in load_models(settings)],
        "model_labels": model_labels(),
        "hidden_cloud": hidden_cloud(),
        "harnesses": [{"id": h["id"], "label": h.get("label", h["id"]), "type": h["type"], "min_ctx": h.get("min_ctx"),
                       "available": h["type"] == "direct" or find_bin(h["command"][0]) is not None}
                      for h in load_harnesses(settings)],
        "presets": _load_presets(),
        "prompts": [{"id": x["id"], "domain": x["domain"], "title": x.get("title", x["id"]),
                     "technique": x.get("technique"), "depends_on": x.get("depends_on")} for x in p["prompts"]],
        "prompts_version": p["version"],
        "defaults": {"max_parallel": settings.max_parallel, "timeout": settings.request_timeout, "harness_timeout": settings.harness_timeout, "retries": settings.retries,
                     "cpu_count": os.cpu_count()},
    }


def _load_presets() -> list[dict]:
    """Préréglages de l'onglet Nouvelle campagne (config/presets.yaml, relu à chaque affichage)."""
    try:
        data = yaml.safe_load((settings.config_dir / "presets.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    return [p for p in data.get("presets") or [] if isinstance(p, dict) and p.get("id") and p.get("label")]
