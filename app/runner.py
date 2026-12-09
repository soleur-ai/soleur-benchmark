"""Exécution d'UN run : appel direct de l'API, ou harnais en ligne de commande."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Callable

import httpx

from .compat import harness_env, kill_tree, resolve_command
from .config import Settings
from .harness_install import find_bin


class Unavailable(RuntimeError):
    """Erreur définitive (ex. commande absente) : inutile de réessayer."""


@dataclass
class RunResult:
    response: str = ""
    latency_s: float = 0.0
    ttft_s: float | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    tokens_estimated: bool = False
    extra: dict = field(default_factory=dict)


Progress = Callable[..., None]  # progress(phase=..., tokens=...) : suivi en direct (voir campaigns.py)


def _noop(**_):
    pass


def estimate_tokens(text: str) -> int:
    """Estimation grossière (~4 caractères par token) quand le serveur ne renvoie pas d'usage."""
    return max(1, len(text) // 4) if text else 0


def cost_usd(model: dict, tokens_in: int | None, tokens_out: int | None) -> float:
    return ((tokens_in or 0) * float(model.get("price_in_per_mtok", 0))
            + (tokens_out or 0) * float(model.get("price_out_per_mtok", 0))) / 1_000_000


async def run_direct(model: dict, context: str, prompt: str, s: Settings, seed: int | None = None,
                     progress: Progress = _noop) -> RunResult:
    """Appel streaming d'une API compatible OpenAI ; mesure la latence et le temps au 1er token."""
    body = {
        "model": model["id"],
        "messages": [{"role": "system", "content": context}, {"role": "user", "content": prompt}],
        "temperature": s.temperature,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if seed is not None:
        body["seed"] = seed
    if model.get("max_tokens"):  # API en ligne : sinon limite par défaut du serveur (réponses longues coupées)
        body["max_tokens"] = int(model["max_tokens"])
    if model.get("reasoning_effort"):  # low | medium | high: less hidden reasoning (config/cloud-catalog.yaml)
        body["reasoning_effort"] = model["reasoning_effort"]
    headers = {"Authorization": f"Bearer {model.get('api_key', '')}"}
    url = model["base_url"].rstrip("/") + "/chat/completions"
    parts: list[str] = []
    usage: dict | None = None
    ttft, finish, reasoned = None, None, False
    progress(phase="prompt")
    t0 = time.perf_counter()
    timeout = httpx.Timeout(s.request_timeout, connect=10)
    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream("POST", url, json=body, headers=headers) as resp:
            if resp.status_code >= 400:
                detail = (await resp.aread()).decode("utf-8", "replace")[:500]
                raise RuntimeError(f"HTTP {resp.status_code} : {detail}")
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except ValueError:
                    continue
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for ch in chunk.get("choices") or []:
                    finish = ch.get("finish_reason") or finish
                    delta = ch.get("delta") or {}
                    piece = delta.get("content")
                    if piece:
                        if ttft is None:
                            ttft = time.perf_counter() - t0
                        parts.append(piece)
                        progress(phase="gen", tokens=len(parts))  # ~1 morceau = 1 token
                    elif delta.get("reasoning") or delta.get("reasoning_content"):
                        # Reasoning model (GLM, DeepSeek…): hidden reasoning comes in its own field, before the answer.
                        reasoned = True
                        progress(phase="think")
    latency = time.perf_counter() - t0
    text = "".join(parts)
    if not text.strip():
        raise empty_answer(usage, finish, reasoned)
    extra = {"finish_reason": finish}
    if usage:
        return RunResult(text, latency, ttft, usage.get("prompt_tokens"), usage.get("completion_tokens"), False, extra)
    return RunResult(text, latency, ttft, estimate_tokens(context + prompt), estimate_tokens(text), True, extra)


def empty_answer(usage: dict | None, finish: str | None, reasoned: bool) -> RuntimeError:
    """Error for a direct call that streamed no text. It says why when the stream tells (a reasoning model that
    used up max_tokens before writing anything, seen with GLM 5.3 on eng-landing: 16,384 tokens of reasoning, no
    answer) and carries the tokens billed all the same (e.usage), so the campaign can record their cost."""
    out = (usage or {}).get("completion_tokens")
    if finish == "length" and reasoned:
        e = RuntimeError(f"empty answer: the model spent all its {out or '?'} output tokens reasoning and reached "
                         "max_tokens before answering")
    elif finish and finish != "stop":
        e = RuntimeError(f"empty answer (finish_reason: {finish})")
    else:
        e = RuntimeError("réponse vide")
    e.usage = {"in": usage.get("prompt_tokens"), "out": out, "finish_reason": finish} if usage else None
    return e


async def _ollama_get(client: httpx.AsyncClient, root: str, path: str, body: dict | None = None) -> dict:
    r = await (client.post(root + path, json=body) if body is not None else client.get(root + path))
    r.raise_for_status()
    return r.json()


async def run_ollama(model: dict, context: str, prompt: str, s: Settings, seed: int | None = None,
                     progress: Progress = _noop) -> RunResult:
    """API native d'Ollama (/api/chat) : comme benchmark.py de l'équipe, on obtient en plus tokens/s,
    done_reason (réponse tronquée), VRAM et part GPU ; le chargement du modèle est exclu par un appel à blanc."""
    root = model["ollama_url"].rstrip("/")
    options = {"temperature": s.temperature, "num_ctx": int(model.get("num_ctx", 8192))}
    if model.get("num_thread"):
        options["num_thread"] = int(model["num_thread"])  # sinon : choix d'Ollama (souvent 2 sur un portable sans GPU)
    if seed is not None:
        options["seed"] = seed
    base = {"model": model["id"], "options": options}
    timeout = httpx.Timeout(s.request_timeout, connect=10)
    async with httpx.AsyncClient(timeout=timeout) as client:
        # appel à blanc : le chargement du modèle ne doit pas compter dans le chrono
        progress(phase="load")
        await _ollama_get(client, root, "/api/chat", {**base, "stream": False,
                          "messages": [{"role": "user", "content": "ok"}], "options": {**options, "num_predict": 1}})
        body = {**base, "stream": True,
                "messages": [{"role": "system", "content": context}, {"role": "user", "content": prompt}]}
        parts: list[str] = []
        final: dict = {}
        ttft = None
        progress(phase="prompt")
        t0 = time.perf_counter()
        async with client.stream("POST", root + "/api/chat", json=body) as resp:
            if resp.status_code >= 400:
                detail = (await resp.aread()).decode("utf-8", "replace")[:500]
                raise RuntimeError(f"HTTP {resp.status_code} : {detail}")
            async for line in resp.aiter_lines():
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise RuntimeError(chunk["error"])
                piece = (chunk.get("message") or {}).get("content")
                if piece:
                    if ttft is None:
                        ttft = time.perf_counter() - t0
                    parts.append(piece)
                    progress(phase="gen", tokens=len(parts))  # Ollama envoie ~1 token par morceau
                elif (chunk.get("message") or {}).get("thinking"):
                    progress(phase="think")  # modèle qui « réfléchit » avant de répondre
                if chunk.get("done"):
                    final = chunk
        latency = time.perf_counter() - t0
        text = "".join(parts)
        if not text.strip():
            raise RuntimeError("réponse vide")
        extra: dict = {"finish_reason": final.get("done_reason")}
        eval_s = (final.get("eval_duration") or 0) / 1e9
        if eval_s:
            extra["tokens_per_s"] = round((final.get("eval_count") or 0) / eval_s, 1)
        try:  # mémoire GPU : /api/ps liste les modèles chargés
            for m in (await _ollama_get(client, root, "/api/ps")).get("models", []):
                if model["id"] in (m.get("name"), m.get("model")) and m.get("size"):
                    extra["vram_mb"] = round(m["size_vram"] / 2**20)
                    extra["gpu_pct"] = round(100 * m["size_vram"] / m["size"])
        except Exception:
            pass
    tin, tout = final.get("prompt_eval_count"), final.get("eval_count")
    est = tin is None or tout is None
    return RunResult(text, latency, ttft, tin if not est else estimate_tokens(context + prompt),
                     tout if not est else estimate_tokens(text), est, extra)


_ctx_models: set[str] = set()  # modèles dérivés déjà créés (vidé si un modèle est supprimé)


async def ensure_ctx_model(model: dict, timeout: float) -> dict:
    """Les harnais passent par l'API compatible OpenAI d'Ollama, qui ignore `num_ctx` (vérifié : le modèle
    se charge en 4096). On crée donc un modèle dérivé `<id>-ctx<N>` avec PARAMETER num_ctx N (API /api/create,
    sans recopier les poids) et le proxy envoie les requêtes du harnais vers lui."""
    n, th = model.get("num_ctx"), model.get("num_thread")
    if model.get("api") != "ollama" or not (n or th):
        return model
    params = {**({"num_ctx": int(n)} if n else {}), **({"num_thread": int(th)} if th else {})}
    name = model["id"] + (f"-ctx{int(n)}" if n else "") + (f"-t{int(th)}" if th else "")
    if name not in _ctx_models:
        root = model["ollama_url"].rstrip("/")
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10)) as client:
            r = await client.post(root + "/api/create", json={"model": name, "from": model["id"],
                                                              "parameters": params, "stream": False})
            if r.status_code >= 400:
                raise RuntimeError(f"création du modèle {name} impossible : HTTP {r.status_code} {r.text[:300]}")
        _ctx_models.add(name)
    return {**model, "id": name}


class UsageCollector:
    """Cumule l'usage des requêtes vues par le proxy, par run."""

    def __init__(self):
        self._d: dict[str, dict] = {}

    def start(self, run_key: str, upstream: dict) -> None:
        # active : requêtes au modèle en cours ; cut : réponses coupées par la fenêtre de contexte ;
        # chunks : morceaux générés (≈ tokens), comptés même quand la requête n'est pas terminée.
        self._d[run_key] = {"upstream": upstream, "in": 0, "out": 0, "calls": 0, "active": 0, "cut": 0, "chunks": 0,
                            "first_byte": None, "seen_usage": False, "num_ctx": upstream.get("num_ctx"),
                            "steps": []}  # [tokens in, tokens out] of each model call, in order

    def get(self, run_key: str) -> dict | None:
        return self._d.get(run_key)

    def pop(self, run_key: str) -> dict | None:
        return self._d.pop(run_key, None)


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def opencode_text(out: str) -> str | None:
    """Réponse finale dans la sortie `opencode run --format json` (une ligne JSON par morceau terminé) : les
    morceaux de texte du DERNIER message. Les messages précédents (« je cherche dans le code… », appels d'outils)
    ne font pas partie de la réponse. None si la sortie n'est pas dans ce format."""
    parts: dict[str, tuple[str, str]] = {}  # id du morceau -> (message, texte) ; l'ordre d'arrivée est conservé
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        part = ev.get("part") if isinstance(ev.get("part"), dict) else ev
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            # un même morceau peut être renvoyé plusieurs fois (mises à jour) : on garde la dernière version
            parts[part.get("id") or str(len(parts))] = (part.get("messageID") or "", part["text"])
    if not parts:
        return None
    last = list(parts.values())[-1][0]
    return "".join(t for m, t in parts.values() if m == last).strip()


# Fichiers produits par un harnais : gardés avec l'essai (affichage, contrôles, partage). Limites pour que la base
# et les fichiers partagés restent légers ; au-delà, le fichier est listé comme « non gardé ».
MAX_FILE_BYTES = 300_000
MAX_FILES_BYTES = 1_000_000
MAX_FILES = 40
_SKIP_DIRS = {".config", ".home", ".git", "node_modules", ".opencode", "__pycache__", ".venv", ".cache"}


def collect_files(workdir: Path, ours: dict[str, bytes]) -> tuple[dict[str, str], list[str]]:
    """Fichiers texte créés ou modifiés par le harnais dans son dossier de travail -> ({chemin: contenu}, ignorés).
    `ours` = fichiers écrits par l'app avant le lancement (AGENTS.md, opencode.json…), ignorés s'ils n'ont pas changé.
    Les liens symboliques ne sont jamais suivis : un harnais ne doit pas pouvoir faire lire un fichier hors du dossier."""
    files: dict[str, str] = {}
    skipped: list[str] = []
    total = 0
    for root, dirs, names in os.walk(workdir, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not (Path(root) / d).is_symlink())
        for name in sorted(names):
            path = Path(root) / name
            rel = path.relative_to(workdir).as_posix()
            if path.is_symlink() or not path.is_file():
                continue
            if path.stat().st_size > MAX_FILE_BYTES:  # taille vérifiée AVANT de lire : jamais de fichier énorme en mémoire
                skipped.append(f"{rel} (trop gros ou trop de fichiers)")
                continue
            raw = path.read_bytes()
            if rel in ours and raw == ours[rel]:
                continue
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError:
                skipped.append(f"{rel} (binaire)")
                continue
            if len(raw) > MAX_FILE_BYTES or total + len(raw) > MAX_FILES_BYTES or len(files) >= MAX_FILES:
                skipped.append(f"{rel} (trop gros ou trop de fichiers)")
                continue
            files[rel] = content
            total += len(raw)
    return files, skipped


def _json_events(out: str) -> list[dict]:
    """Sortie JSON d'un harnais : un tableau JSON, ou une ligne JSON par événement (lignes non JSON ignorées)."""
    # Tableau JSON, éventuellement entouré d'avertissements (la sortie d'erreur du harnais est mêlée à la sortie) :
    # on essaie à partir de chaque ligne qui commence par « [ », jusqu'au dernier « ] ».
    t = out.strip()
    end = t.rfind("]")
    starts = [0] if t.startswith("[") else []
    starts += [i + 1 for i in range(len(t)) if t[i] == "\n" and t[i + 1:i + 2] == "["]
    for i in starts:
        if end > i:
            try:
                v = json.loads(t[i:end + 1])
            except ValueError:
                continue
            if isinstance(v, list):
                return [e for e in v if isinstance(e, dict)]
    evs = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                v = json.loads(line)
            except ValueError:
                continue
            if isinstance(v, dict):
                evs.append(v)
    return evs


def _texts(content) -> str:
    """Texte d'un contenu de message : chaîne, ou liste de morceaux {type: text, text: …}."""
    if isinstance(content, str):
        return content
    return "".join(c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") in ("text", "output_text"))


def parse_output(kind: str, out: str) -> str | None:
    """Réponse finale d'un harnais selon son format de sortie (vérifiés le 23/11/2026 contre un faux modèle).
    None si la sortie n'a pas la forme attendue (l'essai passe alors en erreur, avec la fin de la sortie)."""
    if kind == "opencode-json":
        return opencode_text(out)
    evs = _json_events(out)
    if kind == "result-json":      # Qwen Code : événement {"type": "result", "result": …}
        r = [e for e in evs if e.get("type") == "result" and isinstance(e.get("result"), str)]
        return r[-1]["result"].strip() if r else None
    if kind == "vibe-json":        # Mistral Vibe : dernier message de l'assistant
        r = [e for e in evs if e.get("type") == "message" and e.get("role") == "assistant"]
        return _texts(r[-1].get("content")).strip() if r else None
    if kind == "codex-jsonl":      # Codex : dernier item « agent_message »
        r = [e["item"] for e in evs if e.get("type") == "item.completed" and isinstance(e.get("item"), dict)
             and e["item"].get("type") == "agent_message"]
        return str(r[-1].get("text", "")).strip() if r else None
    if kind == "pi-jsonl":         # Pi : messages de l'événement de fin « agent_end »
        r = [e for e in evs if e.get("type") == "agent_end"]
        msgs = [m for m in (r[-1].get("messages") or []) if isinstance(m, dict) and m.get("role") == "assistant"] if r else []
        return _texts(msgs[-1].get("content")).strip() if msgs else None
    if kind == "openhands-jsonl":  # OpenHands : dernier message de l'agent
        r = [e["llm_message"] for e in evs if e.get("source") == "agent" and isinstance(e.get("llm_message"), dict)
             and e["llm_message"].get("role") == "assistant" and _texts(e["llm_message"].get("content")).strip()]
        return _texts(r[-1].get("content")).strip() if r else None
    if kind == "hermes-text":      # Hermes (-Q) : texte, sans l'avertissement « ⚠ … » ni la ligne « session_id: … »
        lines = [x for x in out.splitlines() if not x.strip().startswith("⚠") and not x.startswith("session_id:")]
        return "\n".join(lines).strip() or None
    return None


def remove_tree(path: Path) -> None:
    """Supprime le dossier d'un essai. Certains harnais (Mistral Vibe) y créent des fichiers et dossiers en lecture
    seule : on rend d'abord tout modifiable, sinon le dossier restait dans /tmp à chaque essai (vu le 23/11/2026)."""
    for root, dirs, _files in os.walk(path):
        for d in dirs:
            try:
                os.chmod(os.path.join(root, d), 0o700)
            except OSError:
                pass
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass

    def _retry_writable(func, p, *_):
        # Windows : un fichier en lecture seule ne peut pas être supprimé tant qu'on ne retire pas cet attribut.
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            func(p)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_retry_writable)
    else:
        shutil.rmtree(path, onerror=_retry_writable)


def _cut_hint(u: dict) -> str:
    n = u.get("cut") or 0
    if not n:
        return ""
    ctx = f" ({u['num_ctx']} tokens)" if u.get("num_ctx") else ""
    return (f" ; le modèle a été coupé {n} fois par la fenêtre de contexte{ctx}, trop petite pour ce harnais "
            "(qui ajoute environ 6 000 tokens d'instructions) : relancer avec une fenêtre plus grande")


def timeout_message(limit: float, elapsed: float, u: dict) -> str:
    """Explique un dépassement de la limite de temps d'un harnais avec ce que le proxy a vu."""
    msg = f"temps limite dépassé : {elapsed:.0f} s (limite des harnais : HARNESS_TIMEOUT={limit:.0f} s)"
    calls, gen = u.get("calls") or 0, max(u.get("out") or 0, u.get("chunks") or 0)
    if calls:
        msg += f" ; {calls} appel(s) au modèle, environ {gen} tokens générés"
        if gen and u.get("first_byte"):
            msg += f" (≈ {gen / max(1.0, elapsed):.1f} tokens/s)"
    if u.get("active"):
        msg += " ; le modèle était encore en train de répondre : modèle trop lent sur ce PC pour cette limite, " \
               "l'augmenter (HARNESS_TIMEOUT) ou prendre un modèle plus petit"
    elif not calls:
        msg += " ; le harnais n'a jamais appelé le modèle"
    return msg + _cut_hint(u)


def _render(obj, mapping: dict):
    if isinstance(obj, str):
        for k, v in mapping.items():
            obj = obj.replace("{" + k + "}", v)
        return obj
    if isinstance(obj, list):
        return [_render(x, mapping) for x in obj]
    return obj


async def run_cli(harness: dict, model: dict, context: str, prompt: str, s: Settings,
                  run_key: str, collector: UsageCollector, progress: Progress = _noop,
                  extra_files: dict[str, str] | None = None) -> RunResult:
    """Lance un harnais dans un dossier neuf. Le modèle est joint via le proxy de mesure.
    extra_files: files written as is (no {placeholder} replacement), e.g. the answer an AI judge must check."""
    workdir = Path(tempfile.mkdtemp(prefix="bench-"))
    try:
        (workdir / "AGENTS.md").write_text(context, encoding="utf-8")
        (workdir / ".config").mkdir()  # configuration utilisateur vide : harnais « nu » (voir harnesses.yaml, env)
        base_url = f"{s.proxy_public_url}/proxy/{run_key}/v1"
        mapping = {"prompt": prompt, "model": model["id"], "base_url": base_url, "workdir": str(workdir),
                   "num_ctx": str(model.get("num_ctx") or "")}
        for name, tpl in (harness.get("files") or {}).items():
            (workdir / name).parent.mkdir(parents=True, exist_ok=True)  # ex. .home/.vibe/config.toml
            (workdir / name).write_text(_render(tpl, mapping), encoding="utf-8")
        for name, content in (extra_files or {}).items():
            target = (workdir / name).resolve()
            if workdir.resolve() not in target.parents:  # never outside the work folder (../, absolute path)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        ours = {p.relative_to(workdir).as_posix(): p.read_bytes() for p in workdir.rglob("*") if p.is_file()}
        cmd = _render(harness["command"], mapping)
        cmd[0] = find_bin(cmd[0]) or cmd[0]  # aussi là où l'onglet Harnais installe (~/.local/bin, ~/.opencode/bin)
        if shutil.which(cmd[0]) is None:
            raise Unavailable(f"harnais pas installé sur ce PC : {cmd[0]} introuvable (onglet Harnais pour l'installer)")
        cmd = resolve_command(cmd)  # Windows : raccourci npm .cmd -> node script.js (prompt multiligne intact)
        progress(phase="prepare")
        collector.start(run_key, await ensure_ctx_model(model, s.request_timeout))
        progress(phase="harness", run_key=run_key)  # appels et tokens lus en direct dans le collecteur
        env = harness_env({
            **os.environ, "OPENAI_BASE_URL": base_url, "OPENAI_API_BASE": base_url,
            # Fausse clé : le proxy ajoute la vraie (API payante) ; l'agent, qui a un shell, ne la voit jamais.
            "OPENAI_API_KEY": "x", "CI": "1", "NO_COLOR": "1",
            # PWD hérité = dossier de l'app : OpenCode s'en sert comme dossier du projet (vérifié). Il ignorait alors
            # le opencode.json du dossier de travail (autre modèle) et pouvait lire le dépôt (réponses attendues).
            "PWD": str(workdir),
            **{k: _render(str(v), mapping) for k, v in (harness.get("env") or {}).items()}})
        t0 = time.perf_counter()
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=str(workdir), env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=s.harness_timeout)
        except TimeoutError:
            u = dict(collector.get(run_key) or {})  # relevé avant l'arrêt du harnais (qui ferme ses requêtes)
            await kill_tree(proc)
            raise RuntimeError(timeout_message(s.harness_timeout, time.perf_counter() - t0, u)) from None
        except asyncio.CancelledError:  # campagne arrêtée : on tue le harnais (et ses sous-processus)
            await kill_tree(proc)
            raise
        latency = time.perf_counter() - t0
        text = _ANSI.sub("", out.decode("utf-8", "replace")).strip()
        if proc.returncode != 0:
            raise RuntimeError(f"code de sortie {proc.returncode} : {text[-500:]}" + _cut_hint(collector.get(run_key) or {}))
        files, skipped = collect_files(workdir, ours)
        if harness.get("output") and harness["output"] != "text":
            parsed = parse_output(harness["output"], text)
            if parsed is None and not files:
                raise RuntimeError(f"sortie du harnais illisible (format attendu : {harness['output']}) : " + text[-300:])
            # Pas de texte final mais un livrable écrit dans un fichier (vu le 24/11 : Qwen + OpenCode écrit la landing
            # page dans index.html sans rien répondre) : l'essai est gardé et les contrôles portent sur les fichiers.
            text = parsed or ""
        if not text and not files:
            raise RuntimeError("sortie vide (et aucun fichier produit)")
        u = collector.get(run_key) or {}
        if not u.get("calls"):
            # Le harnais a répondu sans passer par le modèle choisi (ex. OpenCode branché sur son service de fond,
            # avec un autre modèle) : la réponse ne mesure pas ce modèle, on la refuse.
            raise RuntimeError("le harnais n'a jamais appelé le modèle choisi (il a utilisé un autre modèle ou "
                               "un service déjà lancé) : réponse ignorée")
        # Réponse coupée par le contexte : signalée comme pour un appel direct (« coupée (contexte trop petit) »).
        extra = {"llm_calls": u["calls"], "steps": u.get("steps") or [], "files": files, "files_skipped": skipped,
                 "finish_reason": "length" if u.get("cut") else None}
        if u.get("seen_usage"):
            ttft = (u["first_byte"] - t0) if u.get("first_byte") else None
            return RunResult(text, latency, ttft, u["in"], u["out"], False, extra)
        return RunResult(text, latency, None, estimate_tokens(context + prompt), estimate_tokens(text), True, extra)
    except Exception as e:
        # The calls made before the failure are paid all the same: the caller can record them (e.usage).
        u = collector.get(run_key) or {}
        e.usage = {"in": u.get("in"), "out": u.get("out"), "steps": list(u.get("steps") or [])} if u.get("calls") else None
        raise
    finally:
        collector.pop(run_key)
        if not s.keep_workdirs:
            remove_tree(workdir)
