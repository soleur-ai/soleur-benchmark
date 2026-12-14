"""Configuration : variables d'environnement + fichiers YAML (modèles, harnais, prompts)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parent.parent
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand(value):
    """Remplace ${VAR} et ${VAR:-défaut} dans toutes les chaînes d'une structure YAML."""
    if isinstance(value, str):
        # Comme le shell : ${VAR:-défaut} prend le défaut si VAR est absente OU vide (ex. « SCW_BASE_URL= » dans .env).
        return _VAR.sub(lambda m: os.environ.get(m.group(1)) or m.group(2) or "", value)
    if isinstance(value, list):
        return [_expand(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    config_dir: Path
    prompts_dir: Path
    max_parallel: int
    request_timeout: float
    retries: int
    temperature: float
    proxy_public_url: str
    keep_workdirs: bool
    discover_models: bool = True
    # Un harnais (agent) fait plusieurs appels au modèle avec un long prompt : il lui faut bien plus de temps.
    harness_timeout: float = 1200.0


def get_settings() -> Settings:
    e = os.environ.get
    return Settings(
        data_dir=Path(e("DATA_DIR", str(ROOT / "data"))),
        config_dir=Path(e("CONFIG_DIR", str(ROOT / "config"))),
        prompts_dir=Path(e("PROMPTS_DIR", str(ROOT / "prompts"))),
        max_parallel=max(1, int(e("MAX_PARALLEL", "1"))),
        request_timeout=float(e("REQUEST_TIMEOUT", "300")),
        retries=max(0, int(e("RETRIES", "1"))),
        temperature=float(e("TEMPERATURE", "0.7")),
        proxy_public_url=e("PROXY_PUBLIC_URL", "http://127.0.0.1:8000").rstrip("/"),
        keep_workdirs=e("KEEP_WORKDIRS", "0") == "1",
        discover_models=e("DISCOVER_OLLAMA_MODELS", "1") == "1",
        harness_timeout=float(e("HARNESS_TIMEOUT", "1200")),
    )


def code_version() -> str:
    """Empreinte du code (app/, interface, dépendances) : sert à détecter qu'une ancienne version tourne encore
    après un git pull (le lanceur la redémarre, la page se recharge). Ne dépend pas de git (marche en conteneur)."""
    h = hashlib.sha256()
    files = sorted((ROOT / "app").rglob("*.py")) + sorted((ROOT / "app" / "static").rglob("*")) + [ROOT / "requirements.txt"]
    for f in files:
        if f.is_file() and "__pycache__" not in f.parts:
            h.update(str(f.relative_to(ROOT)).encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:12]


def _load_yaml(path: Path):
    return _expand(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def load_models(s: Settings | None = None) -> list[dict]:
    """Modèles de config/models.yaml (ceux du benchmark, en premier), puis ceux trouvés dans Ollama."""
    s = s or get_settings()
    models = _load_yaml(s.config_dir / "models.yaml").get("models", [])
    from .cloud import user_models  # modèles en ligne ajoutés avec la barre de recherche (data/cloud-models.json)
    ids = {m["id"] for m in models}
    models = models + [m for m in user_models(s) if m["id"] not in ids]
    # Modèles en ligne (API payante) : cachés tant que leur clé n'est pas dans .env (`requires_env`).
    models = [m for m in models if not m.get("requires_env") or os.environ.get(m["requires_env"], "").strip()]
    if s.discover_models:
        models = models + discover_ollama_models(models)
    return models


# Modèles dérivés créés par l'app pour les harnais (<modèle>-ctx<N>, -t<N>) : à ne pas proposer.
_DERIVED = re.compile(r"-(ctx\d+(-t\d+)?|t\d+)$")
_cache: dict[str, tuple[float, list[dict] | None]] = {}


def ollama_url_for(models: list[dict] | None = None) -> str:
    """Adresse d'Ollama : celle du premier modèle `api: ollama` de la config, sinon OLLAMA_URL."""
    ref = next((m for m in (models or []) if m.get("api") == "ollama" and not m.get("discovered")), None)
    return ((ref or {}).get("ollama_url") or os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")).rstrip("/")


def ollama_list(url: str, ttl: float = 15.0) -> list[dict] | None:
    """Modèles installés dans Ollama (/api/tags : nom, taille, détails), en cache quelques secondes. None si injoignable."""
    url = url.rstrip("/")
    hit = _cache.get(url)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    try:
        r = httpx.get(url + "/api/tags", timeout=2)
        items = [m for m in r.json().get("models", []) if m.get("name")] if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        items = None
    _cache[url] = (time.monotonic(), items)
    return items


def clear_ollama_cache() -> None:
    _cache.clear()


def _ollama_tags(url: str, ttl: float = 15.0) -> list[str] | None:
    """Noms des modèles installés dans Ollama. None si injoignable."""
    items = ollama_list(url, ttl)
    return None if items is None else [m["name"] for m in items]


def ollama_entry(model: dict) -> dict | None:
    """Entrée /api/tags du modèle (taille, paramètres, quantification), ou None s'il n'est pas téléchargé."""
    if model.get("api") != "ollama":
        return None
    mid = model["id"]
    for m in ollama_list(model.get("ollama_url") or ollama_url_for()) or []:
        if m["name"] == mid or (":" not in mid and m["name"] == mid + ":latest"):
            return m
    return None


def is_derived(name: str) -> bool:
    """Modèle dérivé créé par l'app pour les harnais (<modèle>-ctx<N>, -t<N>) : il partage les poids de son parent."""
    return bool(_DERIVED.search(name))


def is_installed(model: dict) -> bool | None:
    """Le modèle est-il téléchargé dans Ollama ? None si ce n'est pas un modèle Ollama ou si Ollama ne répond pas."""
    if model.get("api") != "ollama":
        return None
    names = _ollama_tags(model.get("ollama_url") or os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434"))
    if names is None:
        return None
    mid = model["id"]
    return mid in names or (":" not in mid and mid + ":latest" in names)


def discover_ollama_models(configured: list[dict]) -> list[dict]:
    """Modèles présents dans Ollama mais absents de config/models.yaml, avec des réglages par défaut.
    L'adresse d'Ollama est celle du premier modèle `api: ollama` de la config (sinon OLLAMA_URL)."""
    ref = next((m for m in configured if m.get("api") == "ollama"), None)
    url = (ref or {}).get("ollama_url") or os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
    known = set()
    for m in configured:
        known.add(m["id"])
        known.add(m["id"] if ":" in m["id"] else m["id"] + ":latest")
    out = []
    for name in _ollama_tags(url) or []:
        if name in known or _DERIVED.search(name):
            continue
        out.append({"id": name, "label": f"{name} (détecté dans Ollama)", "api": "ollama", "discovered": True,
                    "ollama_url": url, "base_url": url.rstrip("/") + "/v1",
                    "api_key": (ref or {}).get("api_key", "ollama"),
                    "num_ctx": int((ref or {}).get("num_ctx", 8192)),
                    "price_in_per_mtok": 0, "price_out_per_mtok": 0})
    return out


def load_harnesses(s: Settings | None = None) -> list[dict]:
    s = s or get_settings()
    items = _load_yaml(s.config_dir / "harnesses.yaml").get("harnesses", [])
    return [h for h in items if h.get("enabled", True)]


def load_prompts(s: Settings | None = None) -> dict:
    """Returns {context, prompts, version, versions}. `version` = short hash of the context + the whole benchmark
    file (shown in the app); `versions` = {prompt id: version of that prompt} (see prompt_versions)."""
    s = s or get_settings()
    context = (s.prompts_dir / "context.md").read_text(encoding="utf-8")
    raw = (s.prompts_dir / "benchmark.yaml").read_text(encoding="utf-8")
    prompts = yaml.safe_load(raw).get("prompts", [])
    version = global_version(context, raw)
    return {"context": context, "prompts": prompts, "version": version,
            "versions": prompt_versions(context, prompts), "legacy": legacy_versions(s)}


def global_version(context: str, raw: str) -> str:
    return hashlib.sha256((context + "\n---\n" + raw).encode("utf-8")).hexdigest()[:12]


def prompt_versions(context: str, prompts: list[dict]) -> dict[str, str]:
    """Version of each prompt: short hash of the context, of the prompt's own entry (text, checks...) and of the
    version of the prompt it is chained to (depends_on). Two answers to a prompt are comparable when their versions
    are equal: adding, removing or editing ANOTHER prompt changes nothing (comments of the file are ignored too)."""
    by_id = {p["id"]: p for p in prompts}
    out: dict[str, str] = {}

    def version(pid: str, seen: tuple = ()) -> str:
        if pid not in out:
            p = by_id[pid]
            dep = p.get("depends_on")
            parent = version(dep, seen + (pid,)) if dep in by_id and dep not in seen else ""
            entry = json.dumps(p, sort_keys=True, ensure_ascii=False, default=str)
            out[pid] = hashlib.sha256(f"{context}\n---\n{entry}\n---\n{parent}".encode("utf-8")).hexdigest()[:12]
        return out[pid]

    for pid in by_id:
        version(pid)
    return out


def legacy_versions(s: Settings | None = None) -> dict[str, dict[str, str]]:
    """{global version: {prompt id: prompt version}} for the campaigns made before each prompt had its own version
    (they only stored the global version). Generated from the git history by scripts/legacy_prompt_versions.py."""
    s = s or get_settings()
    try:
        raw = yaml.safe_load((s.prompts_dir / "legacy-versions.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return {str(k): v for k, v in (raw.get("versions") or {}).items() if isinstance(v, dict)}


def _campaign_config(campaign: dict | None) -> dict:
    """Config of a campaign: `config` (shared file) or `config_json` (database row); {} when unreadable."""
    cfg = (campaign or {}).get("config")
    if cfg is None and isinstance((campaign or {}).get("config_json"), str):
        try:
            cfg = json.loads(campaign["config_json"])
        except ValueError:
            cfg = None
    return cfg if isinstance(cfg, dict) else {}


def run_prompt_version(pset: dict, campaign: dict | None, prompt_id: str) -> str | None:
    """Version of the prompt an answer was made with. campaign: {prompts_version, config} (config as a dict or as
    config_json), from this PC or from a shared file (untrusted: anything unexpected gives None = unknown)."""
    campaign = campaign or {}
    pv = _campaign_config(campaign).get("prompt_versions")
    if isinstance(pv, dict) and isinstance(pv.get(prompt_id), str):
        return pv[prompt_id]
    gv = campaign.get("prompts_version")
    if gv == pset["version"]:
        return pset["versions"].get(prompt_id)
    old = pset["legacy"].get(gv) if isinstance(gv, str) else None
    return old.get(prompt_id) if isinstance(old, dict) and isinstance(old.get(prompt_id), str) else None


def is_current(pset: dict, campaign: dict | None, prompt_id: str) -> bool:
    """True when the answer was made with the prompt as it is in the benchmark today."""
    v = run_prompt_version(pset, campaign, prompt_id)
    return v is not None and v == pset["versions"].get(prompt_id)


def effective_version(pset: dict, campaign: dict | None, prompt_id: str) -> str | None:
    """Version used to group answers (Compare, leaderboard): the current benchmark version when the answer was made
    with today's prompt, even in a campaign made before other prompts were added; otherwise the campaign's version."""
    if is_current(pset, campaign, prompt_id):
        return pset["version"]
    return (campaign or {}).get("prompts_version")


def campaign_current(pset: dict, campaign: dict | None) -> bool:
    """A campaign is up to date when every prompt it ran is still the same in the benchmark (History, Overview:
    the other campaigns are archived automatically)."""
    ids = _campaign_config(campaign).get("prompts")
    if not isinstance(ids, list) or not ids:
        return (campaign or {}).get("prompts_version") == pset["version"]
    return all(isinstance(i, str) and is_current(pset, campaign, i) for i in ids)


def load_evaluation(s: Settings | None = None) -> dict:
    """Judge criteria and prompts (prompts/evaluation.yaml): {prompts: {id: {criteria, judge_prompt}}}.
    The judge prompt keeps {{company_context}}, {{prompt}} and {{response}} as placeholders (and {{inspection}}
    for `harness: app`: the report of app/page_inspect.py). Not part of the
    benchmark version. Shown in the Benchmark tab and sent to the AI judge (app/judge.py)."""
    s = s or get_settings()
    path = s.prompts_dir / "evaluation.yaml"
    if not path.exists():
        return {"prompts": {}}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    common = [dict(c, scope="common") for c in raw.get("common_criteria") or []]
    out = {}
    for pid, spec in (raw.get("prompts") or {}).items():
        crit = [dict(c, scope="specific") for c in (spec or {}).get("criteria") or []] + common
        lines = "\n".join(f"{n}. {c['id']}: {c['description']}" for n, c in enumerate(crit, 1))
        harness = (spec or {}).get("harness", "none")
        tools = (spec or {}).get("tools") or []
        name = raw.get("default_harness", "opencode")
        text_note = "No tools needed: judge from the text of the answer alone."
        if harness == "none":
            note = text_note
        elif harness == "app":  # the app inspects the page itself, the judge reads its report (app/page_inspect.py)
            note = ("No tools: the app has already inspected the page itself (static analysis of the code, no "
                    "browser, no screenshot). Trust its measurements; judge the rest by reading the code. Where the "
                    "report says to check something, check it in the code.\nReport of the app:\n{{inspection}}")
        else:
            verb = "MUST run" if harness == "required" else "may run"
            note = (f"You run inside the {name} harness. You {verb} these tools before scoring, and base the "
                    "scores on their results rather than on your impression:\n" + "\n".join(f"- {t}" for t in tools))
        base = (raw.get("template") or "").replace("{{criteria}}", lines)
        template = base.replace("{{tools}}", note)
        # text_prompt: same prompt without tools, used when the judge is called without a harness (app/judge.py).
        out[pid] = {"criteria": crit, "judge_prompt": template.strip(), "harness": harness, "tools": tools,
                    "harness_name": name, "inspect": (spec or {}).get("inspect"),
                    "text_prompt": (template if harness == "app" else base.replace("{{tools}}", text_note)).strip()}
    return {"prompts": out}
