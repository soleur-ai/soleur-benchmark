"""Création et exécution des campagnes (produit cartésien modèle × harnais × prompt × répétition)."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, UTC

from .checks import run_checks, verdict
from .config import Settings, is_installed, load_evaluation, load_harnesses, load_models, load_prompts, ollama_entry
from .db import DB
from .judge import (campaign_problem, expected_grade_s, judge_campaign, judge_durations, load_judges,
                    uses_harness)
from .resources import Sampler
from .runner import UsageCollector, cost_usd, Unavailable, run_cli, run_direct, run_ollama
from .share import scrub_secrets

MIN_CTX, MAX_CTX = 512, 1_048_576


def effective_ctx(model: dict, num_ctx: int | None) -> int | None:
    """Fenêtre réellement demandée : celle de la campagne, sinon celle du modèle. Seulement pour Ollama
    (une API compatible OpenAI ne permet pas de la régler)."""
    if model.get("api") != "ollama":
        return None
    return num_ctx or int(model.get("num_ctx", 8192))


def run_cost(model: dict, t_in: int | None, t_out: int | None, measured: float | None) -> float:
    """Stored cost of a run: the cost measured by the provider (sum of the calls' usage.cost, see runner.call_cost)
    when there is one, otherwise tokens x the model's prices."""
    return measured if measured is not None else cost_usd(model, t_in, t_out)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _plausible_memory(extra: dict, model: dict) -> None:
    """Certains modèles (vu avec gemma4:e4b, Ollama 0.40.7) déclarent dans /api/ps une taille chargée bien plus petite
    que leurs poids (364 Mo pour 6,6 Go) : la VRAM et la part GPU seraient fausses. Sous la moitié de la taille du
    modèle téléchargé, on les tient pour inconnues plutôt que d'afficher un chiffre faux."""
    try:
        size = (ollama_entry(model) or {}).get("size")
    except Exception:  # noqa: BLE001
        size = None
    vram = extra.get("vram_mb") or extra.get("model_vram_mb")
    if not size or vram is None:
        return
    loaded = (vram + (extra.get("ram_model_mb") or 0)) * 2**20
    if loaded < 0.5 * size:
        for k in ("vram_mb", "model_vram_mb", "gpu_pct", "gpu_share_pct", "ram_model_mb"):
            extra.pop(k, None)


PREVIOUS_OUTPUT = "{{previous_output}}"


def with_chain_parents(prompt_ids: list[str], prompts: list[dict]) -> list[str]:
    """Chained prompts (`depends_on` in prompts/benchmark.yaml) need the answer to the previous prompt: the previous
    prompts are added to the selection, and everything is put back in benchmark order so a parent comes first."""
    by_id = {p["id"]: p for p in prompts}
    wanted, todo = set(prompt_ids), list(prompt_ids)
    while todo:
        dep = by_id[todo.pop()].get("depends_on")
        if dep and dep not in by_id:
            raise ValueError(f"prompts/benchmark.yaml: depends_on points to an unknown prompt: {dep}")
        if dep and dep not in wanted:
            wanted.add(dep)
            todo.append(dep)
    return [p["id"] for p in prompts if p["id"] in wanted]


def chain_output(row: dict | None) -> str | None:
    """What a chained prompt receives from its parent run: the answer, plus the files written by a harness
    (a harness often writes the deliverable to a file and only answers "done"). None if the parent has no answer."""
    if not row or row.get("status") != "success":
        return None
    text = (row.get("response") or "").strip()
    try:
        files = (json.loads(row["files_json"]) or {}).get("files") or {} if row.get("files_json") else {}
    except (ValueError, TypeError):
        files = {}
    for name, content in sorted(files.items()):
        if content and content.strip() not in text:
            text += f"\n\n--- file: {name} ---\n{content.strip()}"
    return text.strip() or None


class CampaignManager:
    def __init__(self, db: DB, settings: Settings, collector: UsageCollector):
        self.db, self.s, self.collector = db, settings, collector
        self.tasks: dict[int, asyncio.Task] = {}
        self.cancelled: set[int] = set()
        # Suivi en direct des runs en cours (en mémoire) : phase, tokens générés, horodatages.
        self.live: dict[int, dict] = {}
        # Tâches asyncio de chaque run, par campagne : « Arrêter » les annule (run en cours compris).
        self.run_tasks: dict[int, list[asyncio.Task]] = {}
        # Appelé à la fin de chaque campagne (id, statut final) : partage avec l'équipe (voir main.py).
        self.on_finished = None
        # AI judge phase of each campaign (in memory): judge label, answers done / total, errors, answer in progress.
        self.judging: dict[int, dict] = {}

    # ---------- création ----------
    def create(self, name: str, models: list[str], harnesses: list[str], prompt_ids: list[str],
               repetitions: int, num_ctx: int | None = None, num_thread: int | None = None,
               judge: str | None = None) -> int:
        pset = load_prompts(self.s)
        all_models = {m["id"]: m for m in load_models(self.s)}
        all_harn = {h["id"]: h for h in load_harnesses(self.s)}
        by_id = {p["id"]: p for p in pset["prompts"]}
        for label, wanted, known in (("modèle", models, all_models), ("harnais", harnesses, all_harn),
                                     ("prompt", prompt_ids, by_id)):
            if not wanted:
                raise ValueError(f"choisir au moins un {label}")
            bad = [w for w in wanted if w not in known]
            if bad:
                raise ValueError(f"{label} inconnu : {bad}")
        if not 1 <= repetitions <= 50:
            raise ValueError("répétitions : entre 1 et 50")
        prompt_ids = with_chain_parents(prompt_ids, pset["prompts"])
        missing = [m for m in models if is_installed(all_models[m]) is False]
        if missing:
            raise ValueError("modèle(s) non installé(s) dans Ollama : " + ", ".join(missing)
                             + " (ollama pull <modèle>, ou relancer ./start.sh / start.bat qui propose de les télécharger)")
        if num_ctx is not None and not MIN_CTX <= num_ctx <= MAX_CTX:
            raise ValueError(f"fenêtre de contexte : entre {MIN_CTX} et {MAX_CTX} tokens")
        # Un harnais ajoute ~6 000 tokens d'instructions : sous `min_ctx` (config/harnesses.yaml), ses réponses longues
        # sont coupées et l'essai échoue (vu le 24/11 : OpenCode à 8 192 sur le prompt SQL). Inutile de le lancer.
        small = [(all_harn[h], m, effective_ctx(all_models[m], num_ctx)) for h in harnesses for m in models
                 if all_harn[h].get("min_ctx") and (effective_ctx(all_models[m], num_ctx) or 0)
                 and effective_ctx(all_models[m], num_ctx) < int(all_harn[h]["min_ctx"])]
        if small:
            h, m, n = small[0]
            raise ValueError(f"fenêtre de contexte trop petite pour {h.get('label', h['id'])} : {n} tokens pour {m}, il en faut "
                             f"au moins {int(h['min_ctx'])} (ses instructions en prennent environ 6 000). "
                             f"Mettre {int(h['min_ctx'])} ou plus dans « Fenêtre de contexte ».")
        if num_thread is not None and not 1 <= num_thread <= 256:
            raise ValueError("threads CPU : entre 1 et 256")
        if judge and (why := campaign_problem(self.s, judge, models)):
            raise ValueError(why)
        config = {"models": models, "harnesses": harnesses, "prompts": prompt_ids,
                  # version of each prompt run (answers stay comparable when other prompts change)
                  "prompt_versions": {p: pset["versions"][p] for p in prompt_ids},
                  "repetitions": repetitions, "temperature": self.s.temperature,
                  "timeout": self.s.request_timeout, "harness_timeout": self.s.harness_timeout,
                  "retries": self.s.retries,
                  "num_ctx": num_ctx,  # None = valeur de config/models.yaml pour chaque modèle
                  "num_thread": num_thread,  # None = choix d'Ollama
                  "judge": judge or None}  # AI judge (config/judge.yaml) that grades the answers at the end
        cid = self.db.execute(
            "INSERT INTO campaigns(name,created_at,status,prompts_version,config_json) VALUES(?,?,?,?,?)",
            (name or f"Campagne {now()}", now(), "running", pset["version"], json.dumps(config)))
        rows = [(cid, m, h, p, by_id[p]["domain"], rep, "pending", effective_ctx(all_models[m], num_ctx))
                for m in models for h in harnesses for p in prompt_ids for rep in range(1, repetitions + 1)]
        self.db.executemany(
            "INSERT INTO runs(campaign_id,model,harness,prompt_id,domain,repetition,status,num_ctx) VALUES(?,?,?,?,?,?,?,?)",
            rows)
        return cid

    def start(self, cid: int) -> None:
        self.tasks[cid] = asyncio.create_task(self._run_campaign(cid))

    def cancel(self, cid: int) -> None:
        """Arrête la campagne tout de suite : les runs en attente sont annulés et le run en cours est interrompu
        (la requête au modèle est coupée, Ollama arrête alors de générer ; un harnais est tué)."""
        self.cancelled.add(cid)
        for t in self.run_tasks.get(cid, []):
            if not t.done():
                t.cancel()

    # ---------- exécution ----------
    async def _run_campaign(self, cid: int) -> None:
        pset = load_prompts(self.s)
        models = {m["id"]: m for m in load_models(self.s)}
        harn = {h["id"]: h for h in load_harnesses(self.s)}
        prompts = {p["id"]: p for p in pset["prompts"]}
        runs = self.db.query("SELECT id,model,harness,prompt_id,repetition,num_ctx,tokens_in,tokens_out,cost_usd FROM runs WHERE campaign_id=? AND status='pending' ORDER BY id", (cid,))
        sem = asyncio.Semaphore(self.s.max_parallel)
        num_thread = json.loads(self.db.one("SELECT config_json FROM campaigns WHERE id=?", (cid,))["config_json"]).get("num_thread")
        # Chained prompts: one future per run, set to its answer (or None) when the run ends. A chained run waits for
        # the run of its previous prompt with the same model, harness and repetition (outside the semaphore).
        loop = asyncio.get_running_loop()
        done: dict[tuple, asyncio.Future] = {(r["model"], r["harness"], r["prompt_id"], r["repetition"]): loop.create_future()
                                             for r in runs}

        async def previous_output(r: dict, parent: str) -> str | None:
            fut = done.get((r["model"], r["harness"], parent, r["repetition"]))
            if fut is not None:
                return await asyncio.shield(fut)
            # Parent not run this time (retry of the errors only): its answer is already in the database.
            return chain_output(self.db.one(
                "SELECT status, response, files_json FROM runs WHERE campaign_id=? AND model=? AND harness=? AND prompt_id=?"
                " AND repetition=? ORDER BY id DESC LIMIT 1", (cid, r["model"], r["harness"], parent, r["repetition"])))

        async def one(r: dict):
            try:
                await one_inner(r)
            except asyncio.CancelledError:
                # Arrêt demandé : le run (en attente ou en cours) est marqué annulé, la campagne continue de se fermer.
                self.db.execute("UPDATE runs SET status='cancelled', ended_at=?, error=? WHERE id=? AND status IN ('pending','running')",
                                (now(), "arrêté par l'utilisateur", r["id"]))
                self.live.pop(r["id"], None)
            finally:
                fut = done[(r["model"], r["harness"], r["prompt_id"], r["repetition"])]
                if not fut.done():
                    fut.set_result(chain_output(self.db.one("SELECT status, response, files_json FROM runs WHERE id=?", (r["id"],))))

        async def one_inner(r: dict):
            prompt = prompts[r["prompt_id"]]
            if prompt.get("depends_on"):
                prev = await previous_output(r, prompt["depends_on"])
                if prev is None:
                    self.db.execute("UPDATE runs SET status='error', error=?, ended_at=? WHERE id=?",
                                    (f"chained prompt: the previous step ({prompt['depends_on']}) has no answer "
                                     "(failed or stopped)", now(), r["id"]))
                    return
                prompt = {**prompt, "prompt": prompt["prompt"].replace(PREVIOUS_OUTPUT, prev)}
                self.db.execute("UPDATE runs SET prompt_text=? WHERE id=?", (prompt["prompt"], r["id"]))
            async with sem:
                if cid in self.cancelled:
                    self.db.execute("UPDATE runs SET status='cancelled' WHERE id=?", (r["id"],))
                    return
                model = models.get(r["model"])
                if model is None:
                    self.db.execute("UPDATE runs SET status='error', error=?, ended_at=? WHERE id=?",
                                    (f"model {r['model']} not found: removed from Ollama, config/models.yaml or the "
                                     "cloud models, or its API key is missing in .env", now(), r["id"]))
                    return
                if r.get("num_ctx") and model.get("api") == "ollama":
                    model = {**model, "num_ctx": r["num_ctx"]}  # fenêtre choisie pour la campagne
                if num_thread and model.get("api") == "ollama":
                    model = {**model, "num_thread": num_thread}
                await self._execute(r, model, harn[r["harness"]], prompt, pset["context"])

        tasks = self.run_tasks[cid] = [asyncio.create_task(one(r)) for r in runs]
        try:
            await asyncio.gather(*tasks)
            judge = json.loads(self.db.one("SELECT config_json FROM campaigns WHERE id=?", (cid,))["config_json"]).get("judge")
            if judge and cid not in self.cancelled:
                # After all the runs: the judge never disturbs the measures (speed, CPU) of the models under test.
                prog = self.judging[cid] = {"judge": judge, "label": next(
                    (j.get("label", judge) for j in load_judges(self.s)["judges"] if j["id"] == judge), judge)}
                jt = asyncio.create_task(judge_campaign(self.db, self.s, self.collector, cid, judge, prog))
                tasks.append(jt)  # « Arrêter » also stops the judge
                await asyncio.gather(jt, return_exceptions=True)
        finally:
            self.judging.pop(cid, None)
            status = "cancelled" if cid in self.cancelled else "done"
            self.db.execute("UPDATE campaigns SET status=?, finished_at=? WHERE id=?", (status, now(), cid))
            self.tasks.pop(cid, None)
            self.run_tasks.pop(cid, None)
            if self.on_finished:
                try:
                    await self.on_finished(cid, status)
                except Exception:  # le partage ne doit jamais casser une campagne
                    pass

    async def _execute(self, r: dict, model: dict, harness: dict, prompt: dict, context: str) -> None:
        rid = r["id"]
        self.db.execute("UPDATE runs SET status='running', started_at=? WHERE id=?", (now(), rid))
        live = self.live[rid] = {"phase": "start", "started": time.time(), "phase_since": time.time(),
                                 "tokens": 0, "gen_since": None, "attempt": 1, "max_attempts": self.s.retries + 1}

        def progress(**upd):
            if upd.get("phase") and upd["phase"] != live["phase"]:
                live["phase_since"] = time.time()
                if upd["phase"] == "gen":
                    live["gen_since"] = time.time()
            live.update(upd)

        try:
            await self._attempts(r, rid, model, harness, prompt, context, live, progress)
        finally:
            self.live.pop(rid, None)

    async def _attempts(self, r, rid, model, harness, prompt, context, live, progress) -> None:
        error, result, attempts = "", None, 0
        # tokens and $ billed by failed attempts (no answer, still paid). A failed run re-run ("re-run the failed
        # runs") starts from what its earlier attempts recorded: that spend was billed too, and is never overwritten.
        spent = {"in": r.get("tokens_in") or 0, "out": r.get("tokens_out") or 0, "cost": r.get("cost_usd") or 0.0,
                 "finish_reason": None}
        for attempt in range(1, self.s.retries + 2):
            attempts = attempt
            live.update(attempt=attempt, tokens=0, gen_since=None)
            try:
                # Charge de la machine pendant l'essai (processeur, mémoire, carte graphique, place du modèle).
                with Sampler(model.get("ollama_url") if model.get("api") == "ollama" else None, model["id"]) as sampler:
                    if harness["type"] == "direct":
                        runner = run_ollama if model.get("api") == "ollama" else run_direct
                        result = await runner(model, context, prompt["prompt"], self.s, seed=r["repetition"],
                                              progress=progress)
                    else:
                        result = await run_cli(harness, model, context, prompt["prompt"], self.s,
                                               f"r{rid}a{attempt}", self.collector, progress=progress)
                result.extra.update({k: v for k, v in sampler.result.items() if v is not None})
                break
            except Exception as e:  # une erreur ne doit jamais arrêter la campagne
                # Scrubbed before it is written: a harness agent may print an API key it found (shared publicly).
                error = (error + f"\n[essai {attempt}] " if error else f"[essai {attempt}] ") + \
                    scrub_secrets(str(e) or type(e).__name__)
                result = None
                # Visible tout de suite (détail du run, suivi en direct), sans attendre la fin des nouveaux essais.
                self.db.execute("UPDATE runs SET error=? WHERE id=?", (error, rid))
                live["last_error"] = scrub_secrets(str(e) or type(e).__name__)
                u = getattr(e, "usage", None) or {}
                spent["in"] += u.get("in") or 0
                spent["out"] += u.get("out") or 0
                spent["cost"] += run_cost(model, u.get("in"), u.get("out"), u.get("cost"))
                spent["finish_reason"] = u.get("finish_reason") or spent["finish_reason"]
                if isinstance(e, Unavailable):
                    break
        if result is None:
            # Tokens and cost of the failed attempts: they show in the Usage tab (what the run cost, answer or not).
            paid = spent["in"] or spent["out"] or spent["cost"]
            self.db.execute("UPDATE runs SET status='error', attempts=?, ended_at=?, error=?, tokens_in=?, tokens_out=?,"
                            " cost_usd=?, finish_reason=? WHERE id=?",
                            (attempts, now(), error, spent["in"] if paid else None, spent["out"] if paid else None,
                             spent["cost"] if paid else None, spent["finish_reason"], rid))
            return
        progress(phase="checks")
        _plausible_memory(result.extra, model)
        files = result.extra.get("files") or {}
        # Avec un harnais, `harness_checks` (s'il existe) remplace `checks` : contrôles pensés pour des fichiers.
        spec = prompt.get("harness_checks") if harness["type"] != "direct" and "harness_checks" in prompt else prompt.get("checks")
        checks = run_checks(result.response, spec or [], files)
        # Scrubbed like the answer: a harness agent has a shell and may write a key it found into a deliverable.
        files_json = (scrub_secrets(json.dumps({"files": files, "skipped": result.extra.get("files_skipped") or []},
                                               ensure_ascii=False))
                      if harness["type"] != "direct" else None)
        passed = verdict(checks)
        # The run's cost includes what the failed attempts billed before this answer (paid all the same). Its tokens
        # stay those of the answer itself: they describe the answer (length, speed) in the statistics.
        cost = run_cost(model, result.tokens_in, result.tokens_out, result.extra.get("cost_usd")) + spent["cost"]
        self.db.execute(
            """UPDATE runs SET status='success', attempts=?, ended_at=?, latency_s=?, ttft_s=?, tokens_in=?,
               tokens_out=?, tokens_estimated=?, cost_usd=?, response=?, error=?, checks_json=?, passed=?,
               tokens_per_s=?, finish_reason=?, vram_mb=?, gpu_pct=?, files_json=?, llm_calls=?, cpu_pct=?,
               gpu_util_pct=?, vram_peak_mb=?, ram_model_mb=? WHERE id=?""",
            (attempts, now(), result.latency_s, result.ttft_s, result.tokens_in, result.tokens_out, int(result.tokens_estimated), cost,
             scrub_secrets(result.response), error or None, json.dumps(checks, ensure_ascii=False), passed,
             result.extra.get("tokens_per_s"), result.extra.get("finish_reason"),
             result.extra.get("vram_mb") or result.extra.get("model_vram_mb"),
             result.extra.get("gpu_pct") if result.extra.get("gpu_pct") is not None else result.extra.get("gpu_share_pct"),
             files_json, result.extra.get("llm_calls"), result.extra.get("cpu_pct"), result.extra.get("gpu_util_pct"),
             result.extra.get("vram_peak_mb"), result.extra.get("ram_model_mb"), rid))

    # ---------- durées passées ----------
    def durations(self) -> list[dict]:
        """Durée réelle moyenne (début -> fin, chargement compris) des runs réussis, par modèle × harnais × prompt.
        Sert à estimer la durée d'une campagne avant de la lancer et le temps restant pendant."""
        rows = self.db.query("SELECT model, harness, prompt_id, started_at, ended_at FROM runs WHERE status='success' "
                             "AND started_at IS NOT NULL AND ended_at IS NOT NULL")
        acc: dict[tuple, list[float]] = {}
        for r in rows:
            w = (datetime.fromisoformat(r["ended_at"]) - datetime.fromisoformat(r["started_at"])).total_seconds()
            acc.setdefault((r["model"], r["harness"], r["prompt_id"]), []).append(w)
        return [{"model": k[0], "harness": k[1], "prompt_id": k[2], "n": len(v), "mean_s": round(sum(v) / len(v), 1)}
                for k, v in sorted(acc.items())]

    @staticmethod
    def expected(hist: list[dict], model: str, harness: str, prompt_id: str) -> tuple[float | None, int]:
        """Durée attendue : même modèle × harnais × prompt, sinon même modèle × harnais (tous prompts)."""
        same = [h for h in hist if (h["model"], h["harness"], h["prompt_id"]) == (model, harness, prompt_id)]
        if not same:
            same = [h for h in hist if (h["model"], h["harness"]) == (model, harness)]
        n = sum(h["n"] for h in same)
        return (round(sum(h["mean_s"] * h["n"] for h in same) / n, 1), n) if n else (None, 0)

    # ---------- suivi en direct ----------
    def live_status(self, cid: int) -> dict:
        """Runs en cours (phase, tokens, durées) et estimation du temps restant de la campagne."""
        t = time.time()
        running = self.db.query("SELECT id,model,harness,prompt_id,repetition FROM runs WHERE campaign_id=? AND status='running' ORDER BY id", (cid,))
        hist = self.durations()
        out = []
        for r in running:
            lv = dict(self.live.get(r["id"]) or {})
            exp_s, exp_n = self.expected(hist, r["model"], r["harness"], r["prompt_id"])
            u = self.collector.get(lv.get("run_key", "")) if lv.get("run_key") else None
            gen_s = (t - lv["gen_since"]) if lv.get("gen_since") else None
            out.append({**r, "phase": lv.get("phase", "start"), "attempt": lv.get("attempt", 1),
                        "max_attempts": lv.get("max_attempts", 1),
                        "elapsed_s": round(t - lv["started"], 1) if lv.get("started") else None,
                        "phase_elapsed_s": round(t - lv["phase_since"], 1) if lv.get("phase_since") else None,
                        "tokens": lv.get("tokens", 0),
                        "tokens_per_s": round(lv.get("tokens", 0) / gen_s, 1) if gen_s and gen_s > 0.5 else None,
                        "llm_calls": u.get("calls") if u else None,
                        "tokens_out_harness": max(u.get("out") or 0, u.get("chunks") or 0) if u else None,
                        "cut": u.get("cut") if u else None, "last_error": lv.get("last_error"),
                        "expected_s": exp_s, "expected_n": exp_n})
        # Estimation : durée réelle moyenne (début -> fin) des runs déjà terminés de cette campagne.
        done = self.db.query("SELECT started_at, ended_at FROM runs WHERE campaign_id=? AND status IN ('success','error') "
                             "AND started_at IS NOT NULL AND ended_at IS NOT NULL", (cid,))
        walls = [(datetime.fromisoformat(d["ended_at"]) - datetime.fromisoformat(d["started_at"])).total_seconds() for d in done]
        pend = self.db.query("SELECT model, harness, prompt_id FROM runs WHERE campaign_id=? AND status='pending'", (cid,))
        pending = len(pend)
        camp_mean = sum(walls) / len(walls) if walls else None
        # Temps restant : durée attendue de chaque run (historique de cette machine), à défaut la moyenne de la campagne.
        eta, known = 0.0, True
        for x in out:
            e = x["expected_s"] or camp_mean
            if e is None:
                known = False
            else:
                eta += max(0.0, e - (x["elapsed_s"] or 0))
        for p in pend:
            e = self.expected(hist, p["model"], p["harness"], p["prompt_id"])[0] or camp_mean
            if e is None:
                known = False
            else:
                eta += e
        # eta_s = the runs only; the AI judge grades after them, one answer at a time: its own time left is in
        # judging.eta_s and the page adds both up.
        return {"running": out, "pending": pending, "eta_s": round(eta / max(1, self.s.max_parallel)) if known else None,
                "mean_run_s": round(camp_mean) if camp_mean is not None else None,
                "judging": self.judge_status(cid)}

    # ---------- AI judge phase ----------
    def judge_status(self, cid: int, config: dict | None = None, ctx: dict | None = None) -> dict | None:
        """Where the AI judge of a campaign stands (None = no judge): phase waiting (runs not finished),
        grading or done; answers graded / to grade; estimated seconds left (None = unknown).
        ctx: judge config, evaluation prompts and mean grade times, computed once for a list of campaigns."""
        if config is None:
            row = self.db.one("SELECT config_json FROM campaigns WHERE id=?", (cid,))
            config = json.loads(row["config_json"]) if row else {}
        jid = config.get("judge")
        if not jid:
            return None
        ctx = ctx or self.judge_context()
        spec, means = ctx["spec"], ctx["means"].get(jid, {})
        out = {"judge": jid, "label": ctx["labels"].get(jid, jid), "errors": 0, "current": None, "eta_s": None,
               "mean_s": round(sum(means.values()) / len(means), 1) if means else None}
        prog = self.judging.get(cid)
        if prog and prog.get("total") is not None:
            left = prog["modes"][prog["done"]:]
            out.update(phase="grading", done=prog["done"], total=prog["total"], errors=prog["errors"],
                       current=prog["current"])
        elif cid in self.tasks:
            # Runs still going: the judge will grade every answer of a judged prompt not graded yet (estimate).
            rows = self.db.query("SELECT prompt_id FROM runs WHERE campaign_id=? AND status IN ('pending','running','success')"
                                 " AND id NOT IN (SELECT run_id FROM judgments WHERE judge=? AND error IS NULL)", (cid, jid))
            left = ["harness" if uses_harness(spec[r["prompt_id"]]) else "api" for r in rows if r["prompt_id"] in spec]
            out.update(phase="waiting" if prog is None else "grading", done=0, total=len(left))
        else:
            rows = self.db.query("SELECT r.prompt_id, j.verdict FROM runs r LEFT JOIN judgments j ON j.run_id = r.id AND j.judge=?"
                                 " WHERE r.campaign_id=? AND r.status='success'", (jid, cid))
            rows = [r for r in rows if r["prompt_id"] in spec]
            out.update(phase="done", done=sum(1 for r in rows if r["verdict"]), total=len(rows),
                       errors=sum(1 for r in rows if r["verdict"] == "error"), todo=len(self.to_judge(cid, jid, spec)))
            return out
        times = [expected_grade_s(means, m) for m in left]
        if all(t is not None for t in times):
            eta = sum(times)
            if prog and prog.get("current_since") and times:
                eta -= min(times[0], time.time() - prog["current_since"])  # answer being graded right now
            out["eta_s"] = round(max(0.0, eta))
        return out

    def to_judge(self, cid: int, jid: str, spec: dict | None = None) -> list[int]:
        """Successful answers of the campaign the judge still has to grade (never graded, or its grade failed):
        what is left when the app was closed during the AI judge phase, or after a judge error."""
        spec = spec if spec is not None else load_evaluation(self.s)["prompts"]
        rows = self.db.query("SELECT id, prompt_id FROM runs WHERE campaign_id=? AND status='success' AND id NOT IN "
                             "(SELECT run_id FROM judgments WHERE judge=? AND error IS NULL)", (cid, jid))
        return [r["id"] for r in rows if r["prompt_id"] in spec]

    def judge_context(self) -> dict:
        return {"spec": load_evaluation(self.s)["prompts"], "means": judge_durations(self.db),
                "labels": {j["id"]: j.get("label", j["id"]) for j in load_judges(self.s)["judges"]}}

    # ---------- reprise au démarrage ----------
    def recover(self) -> None:
        """Après un redémarrage, les runs « running » deviennent « error » et la campagne est close."""
        self.db.execute("UPDATE runs SET status='error', error='interrompu par un redémarrage' WHERE status='running'")
        self.db.execute("UPDATE runs SET status='cancelled' WHERE status='pending'")
        self.db.execute("UPDATE campaigns SET status='cancelled', finished_at=? WHERE status='running'", (now(),))
