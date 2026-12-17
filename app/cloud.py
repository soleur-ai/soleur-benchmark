"""Online models (paid API: Scaleway, OpenRouter): search in the catalog (config/cloud-catalog.yaml) and in the
provider's live list, add/remove the chosen models (data/cloud-models.json, specific to this PC)."""
from __future__ import annotations

import copy
import json
import logging
import math
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .config import Settings, _load_yaml

log = logging.getLogger(__name__)

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$")
# Models of the live list that are not chat models.
_NOT_CHAT = re.compile(r"embed|whisper|bge|sentence|rerank|tts", re.I)
# Characters removed from a label read from a live list (untrusted): control characters, line/paragraph separators,
# zero-width characters and bidi overrides.
_BAD_CHARS = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_CHAT_ENDPOINT = "/api/v1/chat/completions"
_MAX_PRICE = 10_000  # $ per million tokens; above that a price is malformed
_MAX_TOKENS_BOUND = 10_000_000
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_ERR_TTL = 30  # seconds a failed live-list fetch is remembered (a success: live_models' ttl)
_MAX_LIST_BYTES = 20_000_000  # a larger live-list body is refused: never read past it
_LIST_DEADLINE = 30  # seconds for the whole live-list download (httpx's timeout is per read)
# Body fields an extra_body never sets: they choose the model that answers and carry the usage report the cost is
# read from (the runner and the proxy also set them last). `models` is OpenRouter's fallback list.
_RESERVED_BODY = frozenset({"model", "models", "messages", "input", "stream", "stream_options"})
_live_cache: dict[str, tuple[float, dict[str, dict] | None, str | None]] = {}
_warned: set[tuple] = set()


def _warn_once(key: tuple, msg: str) -> None:
    if key not in _warned:
        _warned.add(key)
        log.warning(msg)


def providers(s: Settings) -> list[dict]:
    """Providers of config/cloud-catalog.yaml, the single reader of that file. A model id listed twice keeps its first
    occurrence (file order) and the later ones are dropped with a warning; a provider whose base_url is not https
    (loopback excepted) is treated as keyless."""
    path = s.config_dir / "cloud-catalog.yaml"
    if not path.exists():
        return []
    try:
        stamp = (str(path), path.stat().st_mtime_ns)
    except OSError:
        stamp = (str(path), 0)
    out, seen = [], set()
    for p in _load_yaml(path).get("providers", []) or []:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        p = dict(p)
        url = urlsplit(str(p.get("base_url", "")))
        if url.scheme != "https" and url.hostname not in _LOOPBACK:
            p["_insecure"] = True
            _warn_once(stamp + ("insecure", p["id"]),
                       f"cloud provider {p['id']}: base_url is not https, its API key will not be used")
        models = []
        for m in p.get("models") or []:
            if not isinstance(m, dict) or not m.get("id"):
                continue
            if m["id"] in seen:
                _warn_once(stamp + ("dup", p["id"], m["id"]),
                           f"cloud catalog: model id {m['id']} is listed twice, the entry of {p['id']} is ignored")
                continue
            seen.add(m["id"])
            models.append(m)
        p["models"] = models
        out.append(p)
    return out


def _num(v, lo: float, hi: float) -> float | None:
    """A real, finite number within [lo, hi], else None (bool and non-numeric strings rejected)."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and lo <= f <= hi else None


def _int(v, lo: int = 1, hi: int = _MAX_TOKENS_BOUND) -> int | None:
    f = _num(v, lo, hi)
    return int(f) if f is not None and f == int(f) else None


def _price(entry: dict, p: dict) -> tuple[float | None, float | None]:
    """($ per Mtok in, $ per Mtok out) of a catalog entry or snapshot: in_usd/out_usd win, else in_eur/out_eur x the
    provider's eur_to_usd (default 1). None when not published."""
    rate = float(p.get("eur_to_usd", 1))

    def one(usd_key, eur_key):
        usd = _num(entry.get(usd_key), 0, _MAX_PRICE)
        if usd is not None:
            return round(usd, 4)
        eur = _num(entry.get(eur_key), 0, _MAX_PRICE)
        return round(eur * rate, 4) if eur is not None else None
    return one("in_usd", "in_eur"), one("out_usd", "out_eur")


def known_prices(s: Settings) -> dict[str, tuple[float, float]]:
    """Model id -> ($ per Mtok in, $ per Mtok out) for every catalog model whose price is published.
    Used to fill in the cost of past answers made while the price was still unknown (stored cost 0 or empty)."""
    out = {}
    for p in providers(s):
        for m in p.get("models") or []:
            pin, pout = _price(m, p)
            if pin is not None and pout is not None:
                out[m["id"]] = (pin, pout)
    return out


def _key(p: dict) -> str:
    if p.get("_insecure"):
        return ""
    return os.environ.get(p.get("key_env", ""), "").strip()


def _extra_body(p: dict, entry: dict) -> dict | None:
    """Provider extra_body with the entry's deep-merged over it at the `provider` key (OpenRouter's routing object).
    Fails closed: a malformed value is dropped with a warning, never the provider's own extra_body, and a provider
    that asks for `data_collection: deny` keeps it whatever the entry says."""
    base, mine = p.get("extra_body") or {}, entry.get("extra_body") or {}
    where = f"cloud provider {p['id']}"
    if not isinstance(base, dict):  # fails closed: the provider's own fields are unknown, so deny is kept
        _warn_once(("extra_body", p["id"]), f"{where}: extra_body is not a mapping, replaced by data_collection: deny")
        base = {"provider": {"data_collection": "deny"}}
    if not isinstance(mine, dict):
        _warn_once(("extra_body", p["id"], entry.get("id")),
                   f"{where}, model {entry.get('id')}: extra_body is not a mapping, ignored")
        mine = {}
    out = {k: v for k, v in copy.deepcopy(base).items() if k not in _RESERVED_BODY}
    for k, v in copy.deepcopy(mine).items():
        if k in _RESERVED_BODY:
            _warn_once(("extra_body.reserved", p["id"], entry.get("id"), k),
                       f"{where}, model {entry.get('id')}: extra_body cannot set {k}, ignored")
        elif k != "provider":
            out[k] = v
        elif not isinstance(v, dict):
            _warn_once(("extra_body.provider", p["id"], entry.get("id")),
                       f"{where}, model {entry.get('id')}: extra_body.provider is not a mapping, ignored")
        else:
            out["provider"] = {**out["provider"], **v} if isinstance(out.get("provider"), dict) else v
    deny = isinstance(base.get("provider"), dict) and base["provider"].get("data_collection") == "deny"
    if deny and out["provider"].get("data_collection") != "deny":
        _warn_once(("extra_body.deny", p["id"], entry.get("id")),
                   f"{where}, model {entry.get('id')}: extra_body cannot override data_collection: deny")
        out["provider"]["data_collection"] = "deny"
    return out or None


def to_model(p: dict, entry: dict) -> dict:
    """Catalog entry (or id found live, with its snapshot) -> model in the format of config/models.yaml."""
    pin, pout = _price(entry, p)
    max_tokens = entry.get("max_tokens") or p.get("max_tokens")
    max_output = _int(entry.get("max_output"))
    if max_output and max_tokens:
        max_tokens = min(int(max_tokens), max_output)
    extra = _extra_body(p, entry)
    strip = [str(k) for k in p.get("strip_body") or [] if isinstance(k, str)]
    return {"id": entry["id"], "label": f"{entry.get('label') or entry['id']} ({p['label']})", "provider": p["label"],
            "provider_id": p["id"], "requires_env": p["key_env"], "api": "openai", "base_url": p["base_url"],
            "api_key": _key(p), "max_tokens": max_tokens,
            **({"reasoning_effort": entry["reasoning_effort"]} if entry.get("reasoning_effort") else {}),
            **({"images": entry["images"]} if isinstance(entry.get("images"), bool) else {}),
            **({"max_output": max_output} if max_output else {}),
            **({"extra_body": extra} if extra else {}),
            **({"strip_body": strip} if strip else {}),
            "price_in_per_mtok": pin or 0, "price_out_per_mtok": pout or 0,
            "price_unknown": pin is None or pout is None, "user_added": True}


def _clean_label(v) -> str | None:
    if not isinstance(v, str):
        return None
    v = " ".join(_BAD_CHARS.sub("", v).split())[:100]
    return v or None


def _snapshot(item: dict) -> dict:
    """Type-checked metadata of a stored or live model: malformed fields are dropped, never the model."""
    out = {}
    label = _clean_label(item.get("label"))
    if label:
        out["label"] = label
    if (ctx := _int(item.get("ctx"))) is not None:
        out["ctx"] = ctx
    for k in ("in_usd", "out_usd"):
        if (v := _num(item.get(k), 0, _MAX_PRICE)) is not None:
            out[k] = v
    if isinstance(item.get("images"), bool):
        out["images"] = item["images"]
    if (mo := _int(item.get("max_output"))) is not None:
        out["max_output"] = mo
    return out


def _store(s: Settings) -> Path:
    return s.data_dir / "cloud-models.json"


def added(s: Settings) -> list[dict]:
    try:
        items = json.loads(_store(s).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(items, list):
        return []
    return [{"provider": str(i.get("provider", "")), "id": str(i["id"]), **_snapshot(i)} for i in items
            if isinstance(i, dict) and _ID.match(str(i.get("id", "")))]


def _save(s: Settings, items: list[dict]) -> None:
    s.data_dir.mkdir(parents=True, exist_ok=True)
    tmp = _store(s).with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_store(s))


def user_models(s: Settings) -> list[dict]:
    """Models added with the search box, with the key read from the environment (never written to disk)."""
    out = []
    provs = {p["id"]: p for p in providers(s)}
    for item in added(s):
        p = provs.get(item.get("provider"))
        if not p:
            continue
        entry = next((m for m in p.get("models") or [] if m["id"] == item["id"]), item)
        out.append(to_model(p, entry))
    return out


def provider_map(s: Settings, provs: list[dict] | None = None) -> dict[str, tuple[str | None, str]]:
    """Model id -> (provider id, provider label): catalog models first (they win), then config/models.yaml entries
    carrying a `provider`, then the models added by search (data/cloud-models.json). The id comes from the provider
    itself, never from its label; a config/models.yaml entry names only a label, so its id is its own `provider_id`,
    else the one catalog provider with that label (None when no provider, or more than one, has it).
    `provs`: cloud.providers(s) when the caller already has it (the catalog is then read once)."""
    provs = providers(s) if provs is None else provs
    out: dict[str, tuple[str | None, str]] = {}
    for p in provs:
        for m in p.get("models") or []:
            out.setdefault(str(m["id"]), (str(p["id"]), str(p.get("label") or p["id"])))
    by_label: dict[str, set[str]] = {}
    for p in provs:
        by_label.setdefault(str(p.get("label") or p["id"]), set()).add(str(p["id"]))
    try:
        models = _load_yaml(s.config_dir / "models.yaml").get("models", []) or []
    except (OSError, ValueError, AttributeError):
        models = []
    for m in models:
        if isinstance(m, dict) and m.get("id") and m.get("provider"):
            label = str(m["provider"])
            ids = by_label.get(label, set())
            pid = str(m["provider_id"]) if m.get("provider_id") else (next(iter(ids)) if len(ids) == 1 else None)
            out.setdefault(str(m["id"]), (pid, label))
    labels = {str(p["id"]): str(p.get("label") or p["id"]) for p in provs}
    for i in added(s):
        if i["provider"] in labels:
            out.setdefault(i["id"], (i["provider"], labels[i["provider"]]))
    return out


def provider_labels(s: Settings) -> dict[str, str]:
    """Model id -> provider label (provider_map without the ids)."""
    return {m: label for m, (_, label) in provider_map(s).items()}


def _can_list(p: dict) -> bool:
    return bool(_key(p)) or bool(p.get("public_models"))


def _parse_live(p: dict, records) -> dict[str, dict]:
    """Records of GET {base_url}/models -> {id: metadata}. Scaleway records only carry an id (empty metadata);
    OpenRouter records carry prices, context, modalities and endpoints, read defensively."""
    excludes = []
    for pat in p.get("exclude") or []:
        try:
            excludes.append(re.compile(str(pat)))
        except re.error:
            _warn_once(("exclude", p["id"], str(pat)), f"cloud provider {p['id']}: invalid exclude pattern {pat!r}")
    out = {}
    for r in records if isinstance(records, list) else []:
        if not isinstance(r, dict):
            continue
        mid = str(r.get("id", ""))
        if not _ID.match(mid) or _NOT_CHAT.search(mid) or any(x.search(mid) for x in excludes):
            continue
        meta: dict = {}
        if "pricing" in r:
            pr = r.get("pricing") if isinstance(r.get("pricing"), dict) else {}
            pin = _num(pr.get("prompt"), 0, _MAX_PRICE / 1e6)
            pout = _num(pr.get("completion"), 0, _MAX_PRICE / 1e6)
            if pin is None or pout is None:
                continue  # unpriced (router models: -1) or malformed price
            meta["in_usd"], meta["out_usd"] = round(pin * 1e6, 4), round(pout * 1e6, 4)
        if "endpoints" in r and not (isinstance(r["endpoints"], list) and _CHAT_ENDPOINT in r["endpoints"]):
            continue  # no chat endpoint (batch-only ids)
        arch = r.get("architecture") if isinstance(r.get("architecture"), dict) else {}
        outs = arch.get("output_modalities")
        if outs is not None and not (isinstance(outs, list) and "text" in outs):
            continue  # not a text model
        ins = arch.get("input_modalities")
        if isinstance(ins, list):
            meta["images"] = "image" in ins
        if (ctx := _int(r.get("context_length"))) is not None:
            meta["ctx"] = ctx
        top = r.get("top_provider") if isinstance(r.get("top_provider"), dict) else {}
        if (mo := _int(top.get("max_completion_tokens"))) is not None:
            meta["max_output"] = mo
        if label := _clean_label(r.get("name")):
            meta["label"] = label
        out[mid] = meta
    return out


def _fetch_list(url: str, headers: dict) -> tuple[int, bytes | None]:
    """(status, body) of GET url, streamed: the body is None when it is over _MAX_LIST_BYTES (announced or counted:
    the download stops there), and the whole download is cut after _LIST_DEADLINE seconds (httpx.TimeoutException)."""
    t0 = time.monotonic()
    with httpx.stream("GET", url, headers=headers, timeout=10) as r:
        if r.status_code != 200:
            return r.status_code, b""
        try:
            announced = int(r.headers.get("content-length") or 0)
        except ValueError:
            announced = 0
        if announced > _MAX_LIST_BYTES:
            return 200, None
        chunks, size = [], 0
        for chunk in r.iter_bytes():
            size += len(chunk)
            if size > _MAX_LIST_BYTES:
                return 200, None
            if time.monotonic() - t0 > _LIST_DEADLINE:
                raise httpx.TimeoutException(f"list not received within {_LIST_DEADLINE} s")
            chunks.append(chunk)
        return 200, b"".join(chunks)


def live_models(p: dict, ttl: float = 600) -> tuple[dict[str, dict] | None, str | None]:
    """Provider's live list (GET {base_url}/models): {id: metadata}. A provider whose list is public
    (`public_models: true`) is always asked without Authorization, even when its key is set; any other provider is
    asked with its key, and not at all without it. A list is kept `ttl` seconds, a failure only _ERR_TTL seconds.
    (None, reason) when there is no key or on error."""
    if not _can_list(p):
        return None, "pas de clé"
    hit = _live_cache.get(p["id"])
    if hit and time.monotonic() - hit[0] < (ttl if hit[1] is not None else _ERR_TTL):
        return hit[1], hit[2]
    models, err = None, None
    try:
        headers = {} if p.get("public_models") else {"Authorization": f"Bearer {_key(p)}"}
        status, body = _fetch_list(p["base_url"].rstrip("/") + "/models", headers)
        if status == 200 and body is None:
            err = f"{p['label']} list too large (over {_MAX_LIST_BYTES // 1_000_000} MB)"
        elif status == 200:
            data = json.loads(body)
            models = _parse_live(p, data.get("data", []) if isinstance(data, dict) else [])
        else:
            err = {401: "clé refusée (401)", 403: "accès refusé (403) : droits de la clé ?"}.get(status,
                                                                                               f"erreur {status}")
    except (httpx.HTTPError, ValueError, AttributeError) as e:
        err = f"{p['label']} injoignable ({type(e).__name__})"
    _live_cache[p["id"]] = (time.monotonic(), models, err)
    return models, err


class CloudIn(BaseModel):
    provider: str
    id: str


def make_router(s: Settings, configured_ids, busy=lambda: False) -> APIRouter:
    """`configured_ids()`: ids of the models already in config/models.yaml (cannot be removed)."""
    router = APIRouter()

    @router.get("/api/cloud/search")
    def search(q: str = ""):
        words = q.lower().split()
        mine = {(i["provider"], i["id"]) for i in added(s)}
        base = set(configured_ids())
        out = []
        status = []
        for p in providers(s):
            live, err = live_models(p)
            status.append({"provider": p["label"], "provider_id": p["id"], "key": bool(_key(p)),
                           "live": live is not None, "error": err, "key_env": p.get("key_env")})
            cat = {m["id"]: m for m in p.get("models") or []}
            for mid in list(cat) + [i for i in live or {} if i not in cat]:
                e = cat.get(mid) or {"id": mid, **(live or {}).get(mid, {})}
                text = f"{mid} {e.get('label', '')}".lower()
                if words and not all(w in text for w in words):
                    continue
                pin, pout = _price(e, p)
                out.append({"provider": p["id"], "provider_label": p["label"], "id": mid,
                            "label": e.get("label") or mid, "ctx": e.get("ctx"), "price_in": pin, "price_out": pout,
                            "in_catalog": mid in cat, "live": None if live is None else mid in live,
                            "added": (p["id"], mid) in mine or mid in base, "default": mid in base})
        return {"providers": status, "items": out[:60], "total": len(out)}

    @router.post("/api/cloud/add")
    def add(body: CloudIn):
        provs = {x["id"]: x for x in providers(s)}
        p = provs.get(body.provider)
        if p is None or not _ID.match(body.id):
            raise HTTPException(400, "fournisseur ou identifiant de modèle invalide")
        items = added(s)
        # One provider per model id: runs, costs and labels are keyed by id only (same rule as the catalog).
        other = next((x for x in provs.values() if x["id"] != p["id"]
                      and (any(m["id"] == body.id for m in x.get("models") or [])
                           or any(i["provider"] == x["id"] and i["id"] == body.id for i in items))), None)
        if other:
            raise HTTPException(409, f"{body.id} is already offered by {other['label']}: "
                                     "a model id can come from one provider only")
        in_catalog = body.id in {m["id"] for m in p.get("models") or []}
        live, _ = live_models(p)
        if not in_catalog and live is None and _can_list(p):
            raise HTTPException(503, f"{p['label']} list unreachable, try again")
        if not in_catalog and body.id not in (live or {}):
            raise HTTPException(400, f"modèle inconnu chez {p['label']} : {body.id}")
        if not any(i["provider"] == p["id"] and i["id"] == body.id for i in items) and body.id not in configured_ids():
            snap = {} if in_catalog else live[body.id]  # already checked by _parse_live, re-checked by added()
            _save(s, items + [{"provider": p["id"], "id": body.id, **snap}])
        return {"ok": True}

    @router.post("/api/cloud/remove")
    def remove(body: CloudIn):
        if busy():  # the running campaign re-reads the model list at each trial
            raise HTTPException(409, "une campagne est en cours : retirez ce modèle après la fin")
        items = added(s)
        kept = [i for i in items if not (i["provider"] == body.provider and i["id"] == body.id)]
        if len(kept) == len(items):
            raise HTTPException(404, f"{body.id} is not among the models added from {body.provider}")
        _save(s, kept)
        return {"ok": True}

    return router
