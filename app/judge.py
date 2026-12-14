"""AI judge ("LLM as judge"): a model outside the benchmark grades the answers against the judge prompts.

- Judges: config/judge.yaml (GLM 5.3 or DeepSeek V4.1 Flash, on Scaleway). Chosen when a campaign is launched
  (every successful answer is then judged at the end of the campaign) or in the window of one answer.
- Judge prompts and criteria: prompts/evaluation.yaml, read by config.load_evaluation (Benchmark tab).
  * harness "required" (run the SQL, recompute in Python, open the page): the judge runs inside the harness
    (OpenCode by default), with the answer saved in the answer/ folder, and must use the listed tools.
  * harness "app" (pages, SQL, shell scripts, CI pipeline): the app inspects the answer itself, never running it
    (app/code_inspect.py, app/page_inspect.py), and the judge reads its report with the answer in one direct API
    call (3,000 to 15,000 tokens instead of 55,000 to 750,000 in OpenCode).
  * harness "optional" or "none": one direct API call, the judge reads the text only (cheaper).
- A judge never grades an answer written by itself or by a model of its own family (self-preference bias).
- The judge does not know which model wrote the answer (blind grading).
- One grade per (answer, judge): judging again replaces it, so both judges can be compared on the same answers.
  Good grades are shared with the team inside the campaign file (shared_judgments, app/main.py _share_payload).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .config import Settings, _load_yaml, load_evaluation, load_harnesses, load_prompts
from . import code_inspect
from .checks import run_checks
from .db import DB
from .harness_install import find_bin
from .runner import UsageCollector, cost_usd, run_cli

# Longest answer sent to the judge (characters, ~50,000 tokens): a bigger answer is cut, and the cut is recorded.
MAX_ANSWER_CHARS = 200_000
_PLACEHOLDER = re.compile(r"\{\{(company_context|prompt|response|inspection)\}\}")
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)
HARNESS_TASK = ("Follow the instructions in AGENTS.md. The answer to evaluate is NOT in AGENTS.md: it is saved in the "
                "answer/ folder. First read answer/response.txt and every file in answer/files/ (the files the "
                "assistant wrote) in full. Run the tools listed in AGENTS.md, then reply ONLY with the JSON object "
                "described there. You have a limited number of steps: do not run the same check twice. If you are "
                "told that the maximum number of steps is reached, still reply ONLY with that JSON object: score what "
                "you could check and name in \"issues\" what you could not check.")
# The step limit (config/harnesses.yaml, opencode > judge): seen 07/12/2026 on eng-tailwind, the judge reached it and
# wrote a summary of its work instead of the JSON, so the grade failed after 20 paid calls.
# Harness mode: AGENTS.md is sent again with EVERY step of the harness, so the answer is not copied into it (measured
# 04/12/2026, Llama 3.3 campaign: up to 271,000 input tokens for one grade, 86 % of the judge's cost). The judge
# reads it once from answer/ with its tools.
HARNESS_ANSWER = ("[Not copied here: the answer is saved in the answer/ folder. Read answer/response.txt and every "
                  "file in answer/files/ in full before scoring. Grade those files as the answer.]")
# Chained prompt (depends_on): the previous step's answer is also saved, so the tools can open or run it.
HARNESS_PREVIOUS = (" This task is a chained step: the answer of the previous step (given in the task) is also saved in "
                    "answer/previous/ (response.txt, plus files/), to compare it with the answer to evaluate.")
_busy: set[tuple[int, str]] = set()  # grades in progress: a double click or a campaign must never pay twice


class JudgeError(Exception):
    """The answer could not be judged. status: 409 = refused before any call (nothing paid), 502 = the call failed.
    t_in, t_out, steps: what the failed grade used anyway (paid), recorded with the error."""

    def __init__(self, message: str, status: int = 502, t_in: int | None = None, t_out: int | None = None,
                 steps: list | None = None):
        super().__init__(message)
        self.status, self.t_in, self.t_out, self.steps = status, t_in, t_out, steps


# ---------- Configuration ----------
def load_judges(s: Settings) -> dict:
    """config/judge.yaml: {default, temperature, max_tokens, judges: [...]} (${VAR} expanded)."""
    path = s.config_dir / "judge.yaml"
    cfg = _load_yaml(path) if path.exists() else {}
    judges = [j for j in cfg.get("judges") or [] if isinstance(j, dict) and j.get("id")]
    ids = [j["id"] for j in judges]
    default = cfg.get("default") if cfg.get("default") in ids else (ids[0] if ids else None)
    return {"default": default, "temperature": float(cfg.get("temperature", 0)),
            "max_tokens": int(cfg.get("max_tokens", 8192)), "timeout": float(cfg.get("timeout", 900)),
            "judges": judges}


def get_judge(s: Settings, judge_id: str | None) -> dict | None:
    return next((j for j in load_judges(s)["judges"] if j["id"] == judge_id), None)


def judge_ready(j: dict) -> str | None:
    """None when the judge can be called, otherwise why not."""
    env = j.get("key_env")
    if env and not os.environ.get(env, "").strip():
        return f"{env} is missing in .env"
    return None


def criteria_version(s: Settings) -> str | None:
    """Short hash of prompts/evaluation.yaml, recorded with each grade to spot grades made with older prompts."""
    path = s.prompts_dir / "evaluation.yaml"
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12] if path.exists() else None


def same_family(judge: dict, model_id: str) -> bool:
    """The answer was written by the judge itself, or by a model of its family (ids compared in lower case)."""
    m = model_id.lower()
    return m == judge["id"].lower() or any(f and str(f).lower() in m for f in judge.get("families") or [])


def uses_harness(spec: dict) -> bool:
    """Only "required" prompts run the judge inside a harness; "optional" and "none" are judged from the text."""
    return spec.get("harness") == "required"


def campaign_problem(s: Settings, judge_id: str, models: list[str]) -> str | None:
    """Why this judge cannot be chosen for a campaign with these models (None = it can)."""
    judge = get_judge(s, judge_id)
    if judge is None:
        return f"unknown AI judge: {judge_id}"
    if why := judge_ready(judge):
        return f"AI judge {judge.get('label', judge_id)}: {why}"
    if not load_evaluation(s)["prompts"]:
        return "AI judge: prompts/evaluation.yaml is missing"
    same = [m for m in models if same_family(judge, m)]
    if same:
        return (f"the AI judge {judge.get('label', judge_id)} cannot grade a model of its own family "
                f"({', '.join(same)}): pick the other judge")
    return None


# ---------- Judge prompt and reply ----------
def fill(template: str, context: str, prompt: str, answer: str, inspection: str = "") -> str:
    """Fills the judge prompt in ONE pass: a placeholder written inside the answer is never replaced."""
    values = {"company_context": context.strip(), "prompt": prompt.strip(), "response": answer,
              "inspection": inspection}
    return _PLACEHOLDER.sub(lambda m: values[m.group(1)], template).strip()


def _files_of(run: dict) -> dict[str, str]:
    try:
        files = (json.loads(run.get("files_json") or "{}") or {}).get("files") or {}
    except (ValueError, AttributeError):
        return {}
    return {str(k): v for k, v in files.items() if isinstance(v, str)}


def answer_text(run: dict) -> tuple[str, bool]:
    """What the judge grades: the final answer, plus the files a harness wrote. Returns (text, cut).
    A <think>...</think> block is the model's reasoning, not its deliverable: several prompts ask for the method
    "not shown" or for "no text around" the output, so the judge must not penalise (or reward) it."""
    text = _THINK.sub("", run.get("response") or "").strip()
    for path, content in _files_of(run).items():
        text += f"\n\n--- File written by the assistant: {path} ---\n{content}"
    if len(text) > MAX_ANSWER_CHARS:
        return text[:MAX_ANSWER_CHARS] + "\n[... answer cut here by the app: too long ...]", True
    return text, False


def answer_files(run: dict, previous: dict | None = None) -> dict[str, str]:
    """The answer saved in the judge's work folder (harness mode), so its tools can run it. For a chained prompt,
    the answer of the previous step goes in answer/previous/ (e.g. the landing page to compare with its Tailwind
    migration, the scripts called by the CI/CD pipeline)."""
    out = {"answer/response.txt": _THINK.sub("", run.get("response") or "").strip()}
    for path, content in _files_of(run).items():
        out["answer/files/" + path.lstrip("/")] = content  # run_cli refuses anything outside the work folder
    if previous:
        out["answer/previous/response.txt"] = _THINK.sub("", previous.get("response") or "").strip()
        for path, content in _files_of(previous).items():
            out["answer/previous/files/" + path.lstrip("/")] = content
    return out


def task_text(task: str) -> str:
    """The task sent to the judge. A chained task contains the whole previous answer: it is cut like an answer."""
    if len(task) > MAX_ANSWER_CHARS:
        return task[:MAX_ANSWER_CHARS] + "\n[... task cut here by the app: too long ...]"
    return task


def parent_of(s: Settings, prompt_id: str) -> str | None:
    """Id of the previous prompt of a chained prompt (benchmark.yaml depends_on), None otherwise."""
    return next((p.get("depends_on") for p in load_prompts(s)["prompts"] if p["id"] == prompt_id), None)


def previous_run(db: DB, run: dict, parent: str) -> dict | None:
    """The run whose answer was given to this chained run: same campaign, model, harness and repetition."""
    return db.one("SELECT response, files_json FROM runs WHERE campaign_id=? AND model=? AND harness=? AND prompt_id=?"
                  " AND repetition=? AND status='success' ORDER BY id DESC LIMIT 1",
                  (run["campaign_id"], run["model"], run["harness"], parent, run["repetition"]))


def _json_object(text: str) -> dict | None:
    text = _THINK.sub("", text or "").strip()
    candidates = [text] + _FENCE.findall(text)
    if "{" in text:
        candidates.append(text[text.index("{"):text.rindex("}") + 1])
    for c in candidates:
        try:
            obj = json.loads(c)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def _score(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and v == int(v) and 1 <= v <= 5:
        return int(v)
    if isinstance(v, str) and v.strip() in {"1", "2", "3", "4", "5"}:
        return int(v.strip())
    return None


SEVERITY_WEIGHT = {"critical": 3, "major": 2, "minor": 1}  # weight of a criterion in the score of an answer (SAE-63)


def severity_of(c: dict) -> str:
    """critical | major | minor, as written in prompts/evaluation.yaml; major when absent or unknown."""
    return c.get("severity") if c.get("severity") in SEVERITY_WEIGHT else "major"


def verdict_of(scores: list[int], missing: int = 0, severities: list[str] | None = None) -> str:
    """Computed by the app, never asked to the judge, from the scores and the severity of each criterion:
    - fail: a score <= 2 on a critical or major criterion;
    - pass: every critical and major score >= 4, every minor one >= 3, nothing missing;
    - partial: otherwise (so a minor criterion never fails an answer, and a minor 3 does not stop a pass).
    A criterion the judge did not score (missing or invalid score) was not verified, so it can never pass."""
    if not scores:
        return "n/a"
    sev = severities or ["major"] * len(scores)
    if any(s <= 2 and v != "minor" for s, v in zip(scores, sev)):
        return "fail"
    ok = all(s >= (3 if v == "minor" else 4) for s, v in zip(scores, sev))
    return "pass" if ok and not missing else "partial"


def parse_reply(text: str, criteria: list[dict]) -> dict:
    """Judge reply -> {scores: [{id, label, score, missing}], issues: [...], verdict}. Raises ValueError if unusable.
    The reply comes from a model: only the expected criteria are kept. An explicit null means "does not apply"
    (allowed by the judge prompt) and is left out of the verdict. A missing or invalid score (absent key, 9,
    "good"...) means the criterion was NOT verified: it is flagged, reported in issues, and blocks a "pass".
    Any "verdict" the model still sends is ignored: the app computes it from the scores."""
    obj = _json_object(text)
    if obj is None:
        raise ValueError("the judge did not reply with a JSON object")
    raw = obj.get("scores") if isinstance(obj.get("scores"), dict) else {}
    # Some judges (DeepSeek) key the scores by the criterion NUMBER of the list ("1", "2"...) instead of its id:
    # the numbers are mapped back to the criteria, in the order they were listed in the judge prompt.
    by_number = not any(c["id"] in raw for c in criteria)
    if by_number:
        raw = {criteria[int(k) - 1]["id"]: v for k, v in raw.items()
               if str(k).strip().isdigit() and 1 <= int(k) <= len(criteria)}
    scores = []
    for c in criteria:
        value = _score(raw.get(c["id"]))
        not_applicable = c["id"] in raw and raw[c["id"]] is None
        scores.append({"id": c["id"], "label": str(c.get("label") or c["id"]), "score": value,
                       "missing": value is None and not not_applicable, "severity": severity_of(c)})
    given = [x["score"] for x in scores if x["score"] is not None]
    if not given:
        raise ValueError("the judge's reply has no usable score")
    issues = [str(i)[:500] for i in (obj.get("issues") if isinstance(obj.get("issues"), list) else [])][:50]
    if by_number:  # "3: reason" -> "<id of criterion 3>: reason", so the reason shows next to its criterion
        issues = [re.sub(r"^\s*(\d+)\s*:", lambda m: f"{criteria[int(m.group(1)) - 1]['id']}:"
                         if 1 <= int(m.group(1)) <= len(criteria) else m.group(0), i) for i in issues]
    missing = [x["id"] for x in scores if x["missing"]]
    issues += [f"{cid}: no valid score in the judge's reply (not verified)" for cid in missing]
    return {"scores": scores, "issues": issues, "verdict": verdict_of(
        given, len(missing), [x["severity"] for x in scores if x["score"] is not None])}


def auto_scores(criteria: list[dict], response: str, files: dict[str, str]) -> tuple[dict[str, dict], list[str]]:
    """Criteria with `auto:` in prompts/evaluation.yaml are yes/no: the app runs their checks (app/checks.py) instead
    of asking the model. All checks pass = 5, any fails = 1 (no check able to decide = not scored, left out).
    Returns ({criterion id: score entry}, issues for the checks that failed)."""
    out, issues = {}, []
    for c in criteria:
        if not c.get("auto"):
            continue
        results = run_checks(response, c["auto"], files)
        decided = [r for r in results if r["ok"] is not None]
        ok = all(r["ok"] for r in decided) if decided else None
        out[c["id"]] = {"id": c["id"], "label": str(c.get("label") or c["id"]), "score": None if ok is None else 5 if ok else 1,
                        "missing": False, "auto": True, "severity": severity_of(c)}
        issues += [f"{c['id']}: checked by the app, {r['detail']}" for r in decided if not r["ok"]]
    return out, issues


def merge_auto(parsed: dict, criteria: list[dict], response: str, files: dict[str, str]) -> dict:
    """Adds the scores of the criteria checked by the app to the judge's, in the order of the criteria list, and
    computes the verdict again on all of them."""
    auto, issues = auto_scores(criteria, response, files)
    if not auto:
        return parsed
    judged = {x["id"]: x for x in parsed["scores"]}
    scores = [auto.get(c["id"]) or judged[c["id"]] for c in criteria if c["id"] in auto or c["id"] in judged]
    scored = [x for x in scores if x["score"] is not None]
    return {"scores": scores, "issues": parsed["issues"] + issues,
            "verdict": verdict_of([x["score"] for x in scored], sum(1 for x in scores if x["missing"]),
                                  [x.get("severity", "major") for x in scored])}


# ---------- Calling the judge ----------
# Wait before another try after a refused connection or a gateway error (× the try number; set to 0 by the tests).
RETRY_DELAY_S = 3
# Refused by the gateway before any answer (nothing paid): tried again. Seen 07/12/2026: HTTP 504 in 2 s on two
# grades of the same campaign, which then stayed in error.
RETRY_STATUS = {429, 500, 502, 503, 504}
TRIES = 3


async def call_api(judge: dict, prompt: str, cfg: dict, timeout: float) -> tuple[str, int | None, int | None]:
    """One streamed call to the judge (OpenAI-compatible API). Returns (text, tokens in, tokens out).
    Streamed because Scaleway's gateway cuts a long silent request (HTTP 500 / 502 after ~2-3 minutes of hidden
    reasoning, seen 01/12/2026): a stream keeps the connection alive until the judge has finished."""
    body = {"model": judge["id"], "messages": [{"role": "user", "content": prompt}],
            "temperature": cfg["temperature"], "max_tokens": cfg["max_tokens"],
            "stream": True, "stream_options": {"include_usage": True}}
    if judge.get("reasoning_effort"):  # config/judge.yaml: less hidden reasoning = faster and cheaper grades
        body["reasoning_effort"] = judge["reasoning_effort"]
    url = judge["base_url"].rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {judge.get('api_key', '')}"}
    text, finish, usage = "", None, {}
    for attempt in range(1, TRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10)) as client:
                async with client.stream("POST", url, json=body, headers=headers) as r:
                    if r.status_code >= 400:
                        detail = (await r.aread()).decode("utf-8", "replace")
                        if r.status_code in RETRY_STATUS and attempt < TRIES:
                            await asyncio.sleep(RETRY_DELAY_S * attempt)
                            continue
                        tries = f" (tried {attempt} times)" if attempt > 1 else ""
                        raise JudgeError(f"judge error HTTP {r.status_code}{tries}: {detail[:300]}")
                    async for line in r.aiter_lines():
                        if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(line[5:])
                        except ValueError:
                            continue
                        usage = chunk.get("usage") or usage
                        for c in chunk.get("choices") or []:
                            text += (c.get("delta") or {}).get("content") or ""
                            finish = c.get("finish_reason") or finish
            break
        except httpx.ConnectError as e:
            # Connection refused before the request was sent (nothing paid): network hiccup, proxy, or a server
            # with a wrong TLS certificate (seen once on Scaleway, 01/12/2026). Tried again after 3 s, then 6 s.
            if attempt == TRIES:
                raise JudgeError(f"judge unreachable (tried {TRIES} times): {e}")
            await asyncio.sleep(RETRY_DELAY_S * attempt)
        except httpx.TimeoutException:
            raise JudgeError(f"the judge did not answer within {int(timeout)} s (timeout in config/judge.yaml)")
        except httpx.HTTPError as e:
            raise JudgeError(f"judge unreachable: {e}")
    if not text.strip():
        hint = " (it ran out of max_tokens, probably while reasoning)" if finish == "length" else ""
        # The tokens were billed all the same (a judge that reasoned up to max_tokens): kept with the error.
        raise JudgeError("the judge returned an empty reply" + hint, 502, usage.get("prompt_tokens"),
                         usage.get("completion_tokens"))
    return text, usage.get("prompt_tokens"), usage.get("completion_tokens")


async def call_harness(judge: dict, harness: dict, prompt: str, files: dict[str, str], s: Settings,
                       collector: UsageCollector, run_key: str,
                       task: str = HARNESS_TASK) -> tuple[str, int | None, int | None, list]:
    """The judge runs inside the harness (same proxy and isolation as a benchmark run): the judge prompt is
    AGENTS.md, the answer is in answer/. The proxy adds the API key: the judge's shell never sees it.
    Returns (reply, tokens in, tokens out, [[tokens in, tokens out] of each model call])."""
    try:
        res = await run_cli(judge_variant(harness), {**judge, "api": "openai"}, prompt, task, s, run_key, collector,
                            extra_files=files)
    except Exception as e:  # noqa: BLE001 — harness missing, timeout, exit code...: the grade fails, not the app
        u = getattr(e, "usage", None) or {}  # calls made before the failure (paid)
        raise JudgeError(f"judge in {harness.get('label', harness['id'])}: {e}", 502,
                         u.get("in"), u.get("out"), u.get("steps")) from None
    return res.response, res.tokens_in, res.tokens_out, (res.extra or {}).get("steps") or []


def judge_variant(harness: dict) -> dict:
    """The harness as the judge runs it: its `judge:` block (config/harnesses.yaml) replaces the command and the
    files, to send fewer tokens (fewer tools, step limit, no title call). Benchmark runs never use it."""
    return {**harness, **{k: v for k, v in (harness.get("judge") or {}).items() if k in ("command", "files", "env")}}


# ---------- One answer ----------
def load_run(db: DB, rid: int) -> dict | None:
    return db.one("SELECT r.*, c.prompts_version FROM runs r JOIN campaigns c ON c.id = r.campaign_id WHERE r.id=?", (rid,))


def refusal(s: Settings, run: dict, judge: dict, spec: dict | None, version: str) -> str | None:
    """Why this judge cannot grade this answer, checked BEFORE any paid call (None = it can)."""
    if why := judge_ready(judge):
        return why
    if spec is None:
        return f"no judge prompt for {run['prompt_id']} in prompts/evaluation.yaml"
    if run["status"] != "success" or not answer_text(run)[0].strip():
        return "only a successful answer can be judged"
    if run.get("prompts_version") != version:
        return "this answer was made with an older version of the benchmark prompts"
    if parent_of(s, run["prompt_id"]) and not run.get("prompt_text"):
        return "chained prompt: the task actually sent (with the previous answer) was not saved with this answer"
    if same_family(judge, run["model"]):
        return f"this answer was written by a model of the same family as {judge.get('label', judge['id'])}: pick the other judge"
    if uses_harness(spec):
        harness = next((h for h in load_harnesses(s) if h["id"] == spec["harness_name"]), None)
        if harness is None or harness.get("type") != "cli":
            return f"the judge must run in the harness {spec['harness_name']}, which is not in config/harnesses.yaml"
        if not (find_bin(harness["command"][0]) or shutil.which(harness["command"][0])):
            return f"the judge must run in {harness.get('label', harness['id'])}, not installed on this PC (Harnesses tab)"
    return None


def _out(row: dict, label: str, current_version: str | None) -> dict:
    return {"judge": row["judge"], "judge_label": label, "mode": row["mode"],
            "criteria_version": row["criteria_version"], "current": row["criteria_version"] == current_version,
            "created_at": row["created_at"], "verdict": row["verdict"], "error": row["error"],
            "scores": json.loads(row["scores_json"]), "issues": json.loads(row["issues_json"]),
            "answer_cut": bool(row["answer_cut"]), "tokens_in": row["tokens_in"], "tokens_out": row["tokens_out"],
            "cost_usd": row["cost_usd"], "latency_s": row["latency_s"], "llm_calls": row.get("llm_calls"),
            "steps": json.loads(row["steps_json"]) if row.get("steps_json") else None}


async def judge_run(db: DB, s: Settings, collector: UsageCollector, rid: int, judge_id: str) -> dict:
    """Grades one answer with one judge and stores the grade. Raises JudgeError (409: refused, nothing paid;
    502: the call failed, stored as an error unless a previous good grade exists)."""
    run = load_run(db, rid)
    if run is None:
        raise JudgeError("unknown run", 404)
    cfg = load_judges(s)
    judge = next((j for j in cfg["judges"] if j["id"] == judge_id), None)
    if judge is None:  # only the judges of config/judge.yaml: never a model id chosen by the page
        raise JudgeError(f"unknown judge: {judge_id}", 400)
    prompts = load_prompts(s)
    spec = load_evaluation(s)["prompts"].get(run["prompt_id"])
    if why := refusal(s, run, judge, spec, prompts["version"]):
        raise JudgeError(why, 409)
    task = next((p["prompt"] for p in prompts["prompts"] if p["id"] == run["prompt_id"]), None)
    if task is not None and run.get("prompt_text"):
        task = run["prompt_text"]  # chained prompt: the task as sent, with the previous answer filled in
    if task is None:
        raise JudgeError(f"the prompt {run['prompt_id']} is no longer in the benchmark", 409)
    key = (rid, judge_id)
    if key in _busy:
        raise JudgeError("this answer is already being judged by this judge", 409)
    _busy.add(key)
    task = task_text(task)
    version, mode = criteria_version(s), ("harness" if uses_harness(spec) else "api")
    answer, cut = answer_text(run)
    t0 = time.perf_counter()

    def store(verdict, scores, issues, error, t_in=None, t_out=None, steps=None):
        db.execute(
            "INSERT OR REPLACE INTO judgments (run_id, judge, mode, criteria_version, created_at, verdict, scores_json,"
            " issues_json, error, answer_cut, tokens_in, tokens_out, cost_usd, latency_s, llm_calls, steps_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, judge_id, mode, version, datetime.now().isoformat(timespec="seconds"), verdict, json.dumps(scores),
             json.dumps(issues), error, int(cut), t_in, t_out, round(cost_usd(judge, t_in, t_out), 6),
             round(time.perf_counter() - t0, 2), len(steps) if steps else None, json.dumps(steps) if steps else None))

    try:
        if mode == "harness":
            harness = next(h for h in load_harnesses(s) if h["id"] == spec["harness_name"])
            parent = parent_of(s, run["prompt_id"])
            previous = previous_run(db, run, parent) if parent else None
            cut = False  # the judge reads the whole answer from answer/ (never cut there)
            text, t_in, t_out, steps = await call_harness(
                judge, harness, fill(spec["judge_prompt"], prompts["context"], task, HARNESS_ANSWER),
                answer_files(run, previous), s, collector,
                f"judge{rid}-{re.sub(r'[^a-z0-9]', '', judge_id.lower())}",
                HARNESS_TASK + (HARNESS_PREVIOUS if previous else ""))
        else:
            report = ""
            if spec.get("harness") == "app":  # measured by the app, free: the judge reads the report
                parent = parent_of(s, run["prompt_id"])
                previous = previous_run(db, run, parent) if parent else None
                try:  # in a thread: node, bash -n, shellcheck, actionlint take a few seconds
                    report = await asyncio.to_thread(code_inspect.inspection, spec.get("inspect") or "page",
                                                     run, previous)
                except Exception as e:  # noqa: BLE001 — a page the parser chokes on: graded from the code alone
                    report = f"The app could not inspect the page ({e.__class__.__name__}): judge from the code."
            text, t_in, t_out = await call_api(
                judge, fill(spec["text_prompt"], prompts["context"], task, answer, report), cfg, cfg["timeout"])
            steps = None
        try:
            parsed = merge_auto(parse_reply(text, spec["asked"]), spec["criteria"], run.get("response") or "",
                                _files_of(run))
        except ValueError as e:  # the calls were made and paid: their tokens are kept with the error
            raise JudgeError(f"{e}. Start of the reply: {text[:200]}", 502, t_in, t_out, steps) from None
        store(parsed["verdict"], parsed["scores"], parsed["issues"], None, t_in, t_out, steps)
    except JudgeError as e:
        # A failed retry never erases a good grade; otherwise the failure is visible in the answer window.
        if not db.one("SELECT 1 FROM judgments WHERE run_id=? AND judge=? AND error IS NULL", key):
            store("error", [], [], str(e)[:1000], e.t_in, e.t_out, e.steps)
        raise
    finally:
        _busy.discard(key)
    row = db.one("SELECT * FROM judgments WHERE run_id=? AND judge=?", key)
    return _out(row, judge.get("label", judge_id), version)


async def judge_campaign(db: DB, s: Settings, collector: UsageCollector, cid: int, judge_id: str,
                         progress: dict) -> None:
    """Grades, one after the other, the successful answers of a campaign not yet graded by this judge.
    Runs after the benchmark runs, so the judge never slows down or disturbs the measures (speed, CPU)."""
    spec = load_evaluation(s)["prompts"]
    runs = db.query("SELECT id, prompt_id FROM runs WHERE campaign_id=? AND status='success' AND id NOT IN "
                    "(SELECT run_id FROM judgments WHERE judge=? AND error IS NULL) ORDER BY id", (cid, judge_id))
    runs = [r for r in runs if r["prompt_id"] in spec]
    # modes: api or harness for each answer, in order, to estimate the time left (Campaigns tab).
    progress.update(total=len(runs), done=0, errors=0, current=None, current_since=None,
                    modes=["harness" if uses_harness(spec[r["prompt_id"]]) else "api" for r in runs])
    for r in runs:
        progress["current"], progress["current_since"] = r["id"], time.time()
        try:
            await judge_run(db, s, collector, r["id"], judge_id)
        except JudgeError:
            progress["errors"] += 1  # stored with the answer, can be judged again from its window
        progress["done"] += 1
    progress["current"] = progress["current_since"] = None


def judge_durations(db: DB) -> dict[str, dict[str, float]]:
    """Mean time to grade one answer, per judge and mode (api | harness), from the grades kept on this PC.
    Used to estimate how long the AI judge phase of a campaign takes."""
    rows = db.query("SELECT judge, mode, AVG(latency_s) AS s, COUNT(*) AS n FROM judgments "
                    "WHERE error IS NULL AND latency_s IS NOT NULL GROUP BY judge, mode")
    out: dict[str, dict[str, float]] = {}
    for r in rows:
        out.setdefault(r["judge"], {})[r["mode"]] = round(r["s"], 1)
    return out


def expected_grade_s(means: dict[str, float], mode: str) -> float | None:
    """Expected time for one grade: same mode, else the other mode (better than nothing), else unknown."""
    return means.get(mode) or next(iter(means.values()), None)


# ---------- Sharing with the team ----------
VERDICTS = ("pass", "partial", "fail", "n/a")


def shared_judgments(db: DB, s: Settings, rid: int) -> list[dict]:
    """The good grades of one answer, written into the shared campaign file (app/main.py _share_payload) so that the
    other members see them. Failed grades stay on this PC."""
    lab = {j["id"]: j.get("label", j["id"]) for j in load_judges(s)["judges"]}
    rows = db.query("SELECT * FROM judgments WHERE run_id=? AND error IS NULL ORDER BY created_at DESC", (rid,))
    return [{k: v for k, v in _out(r, lab.get(r["judge"], r["judge"]), None).items() if k not in ("current", "error")}
            for r in rows]


def good_judgments(db: DB, s: Settings) -> dict[int, list[dict]]:
    """The good grades of every answer of this PC, newest first, by run id (one query: Compare reads them all)."""
    lab, version = {j["id"]: j.get("label", j["id"]) for j in load_judges(s)["judges"]}, criteria_version(s)
    out: dict[int, list[dict]] = {}
    for r in db.query("SELECT * FROM judgments WHERE error IS NULL ORDER BY created_at DESC"):
        out.setdefault(r["run_id"], []).append(_out(r, lab.get(r["judge"], r["judge"]), version))
    return out


def grade_score(g: dict) -> float | None:
    """Mean of the criterion scores (1-5) of one grade, weighted by severity (critical 3, major 2, minor 1; a grade
    made before the severities counts every criterion as major). None when the judge gave no score."""
    xs = [(x["score"], SEVERITY_WEIGHT.get(x.get("severity"), 2)) for x in g.get("scores") or []
          if isinstance(x.get("score"), (int, float))]
    return round(sum(s * w for s, w in xs) / sum(w for _, w in xs), 2) if xs else None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def clean_shared_judgments(raw, current_version: str | None) -> list[dict]:
    """Grades read from a file pushed by another PC: untrusted, so every field is forced to the expected type."""
    out = []
    for g in raw if isinstance(raw, list) else []:
        if not isinstance(g, dict) or g.get("verdict") not in VERDICTS:
            continue
        scores = [{"id": str(x.get("id", ""))[:80], "label": str(x.get("label") or x.get("id", ""))[:200],
                   "score": _score(x.get("score")), "missing": x.get("missing") is True,
                   "severity": x.get("severity") if x.get("severity") in SEVERITY_WEIGHT else "major",
                   **({"auto": True} if x.get("auto") is True else {})}
                  for x in (g.get("scores") if isinstance(g.get("scores"), list) else []) if isinstance(x, dict)][:50]
        issues = [str(i)[:500] for i in (g.get("issues") if isinstance(g.get("issues"), list) else [])][:50]
        cv = g.get("criteria_version") if isinstance(g.get("criteria_version"), str) else None
        out.append({"judge": str(g.get("judge") or "?")[:80], "judge_label": str(g.get("judge_label") or g.get("judge") or "?")[:200],
                    "mode": "harness" if g.get("mode") == "harness" else "api", "criteria_version": cv,
                    "current": cv is not None and cv == current_version, "created_at": str(g.get("created_at") or "")[:40],
                    "verdict": g["verdict"], "error": None, "scores": scores, "issues": issues,
                    "answer_cut": bool(g.get("answer_cut")),
                    **{k: _num(g.get(k)) for k in ("tokens_in", "tokens_out", "cost_usd", "latency_s")}})
    return out


# ---------- API ----------
class JudgeIn(BaseModel):
    judge: str


def make_router(db: DB, s: Settings, collector: UsageCollector, on_judged=None) -> APIRouter:
    """on_judged(campaign_id): called after an answer is graded from its window (app/main.py shares the campaign
    again, so the team also sees grades given after the campaign)."""
    router = APIRouter()

    def labels() -> dict[str, str]:
        return {j["id"]: j.get("label", j["id"]) for j in load_judges(s)["judges"]}

    @router.get("/api/judge")
    def judges():
        cfg, ev = load_judges(s), load_evaluation(s)["prompts"]
        return {"default": cfg["default"],
                "judges": [{"id": j["id"], "label": j.get("label", j["id"]), "unavailable": judge_ready(j)}
                           for j in cfg["judges"]],
                "prompts": {pid: ("harness" if uses_harness(p) else "api") for pid, p in ev.items()},
                # mean seconds per grade, {judge: {api|harness: s}}: New campaign adds it to the estimated duration
                "durations": judge_durations(db)}

    @router.get("/api/runs/{rid}/judgments")
    def judgments(rid: int):
        run = load_run(db, rid)
        if not run:
            raise HTTPException(404, "unknown run")
        cfg, version, lab = load_judges(s), criteria_version(s), labels()
        spec = load_evaluation(s)["prompts"].get(run["prompt_id"])
        pv = load_prompts(s)["version"]
        rows = db.query("SELECT * FROM judgments WHERE run_id=? ORDER BY created_at DESC", (rid,))
        return {"judgments": [_out(r, lab.get(r["judge"], r["judge"]), version) for r in rows],
                "mode": spec and ("harness" if uses_harness(spec) else "api"),
                "refused": {j["id"]: refusal(s, run, j, spec, pv) for j in cfg["judges"]}}

    @router.post("/api/runs/{rid}/judge")
    async def judge_one(rid: int, body: JudgeIn):
        try:
            out = await judge_run(db, s, collector, rid, body.judge)
        except JudgeError as e:
            raise HTTPException(e.status, str(e))
        if on_judged:
            on_judged(load_run(db, rid)["campaign_id"])
        return out

    @router.get("/api/campaigns/{cid}/judgments")
    def campaign_judgments(cid: int):
        """Verdict shown for each answer of the campaign: the grade of the campaign's judge (the one chosen at
        launch), otherwise the latest good grade of another judge (an answer graded by hand from its window
        with another judge, or a campaign launched without a judge). `counts`: the campaign's judge only."""
        c = db.one("SELECT config_json FROM campaigns WHERE id=?", (cid,))
        if not c:
            raise HTTPException(404, "unknown campaign")
        jid = json.loads(c["config_json"]).get("judge")
        rows = db.query("SELECT j.run_id, j.judge, j.verdict, j.error FROM judgments j JOIN runs r ON r.id = j.run_id "
                        "WHERE r.campaign_id=? ORDER BY j.created_at DESC", (cid,))
        lab = labels()
        counts: dict[str, int] = {}
        picked: dict[str, dict] = {}
        for r in rows:
            if r["judge"] == jid:
                counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
            key, cur = str(r["run_id"]), picked.get(str(r["run_id"]))
            if r["judge"] == jid and (cur is None or cur["judge"] != jid):
                picked[key] = r  # the campaign's judge first, even a failed grade (shown as "error")
            elif cur is None and r["error"] is None:
                picked[key] = r  # newest good grade of another judge (rows are newest first)
        return {"judge": jid, "judge_label": lab.get(jid, jid) if jid else None, "counts": counts,
                "verdicts": {k: r["verdict"] for k, r in picked.items()},
                "judges": {k: lab.get(r["judge"], r["judge"]) for k, r in picked.items()}}

    return router
