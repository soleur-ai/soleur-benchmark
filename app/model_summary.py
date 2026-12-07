"""One-line profile of each model, written by the AI judge from the statistics of app/strengths.py.

The judge never sees answers, only numbers computed by the app (score, gaps per department and per criterion, the
departments not evaluated). It may only PICK its tags among the candidates the app computed, and write one sentence:
a tag or a figure it invents is dropped. Its reply is untrusted text: the page always displays it escaped.
One call per model (a few hundred tokens); the summary is stored with a hash of the statistics, so a summary written
before new grades arrived is shown as out of date instead of silently kept.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

from .config import Settings
from .db import DB
from .judge import JudgeError, _json_object, call_api, get_judge, judge_ready, load_judges, same_family
from .runner import cost_usd

MAX_CHARS = 200   # longest summary kept
MAX_TAGS = 3
_busy: set[str] = set()

PROMPT = """You write the one-line profile of an AI model on a leaderboard, to help a team pick a model for a task.
You only have the statistics below, computed from AI judge grades of its answers on the same prompts as other models.
Never invent anything: no figure, department or skill that is not in the statistics.

Model: {model}
Overall score: {score} / 5 (grades compared with the other models, adjusted for the prompts it was not tested on)
Answers graded: {answers}, prompts: {prompts}
Departments NOT evaluated (too few graded answers, say nothing about them except that they are not evaluated): {missing}

Strength / weakness candidates ("gap" = points above (+) or below (-) the model's own average level):
{candidates}

Reply with one JSON object and nothing else:
{{"summary": "<one sentence, {chars} characters at most, plain words>", "tags": ["<key>", ...]}}
"tags": at most {max_tags} keys copied from the candidates above, the most useful to someone choosing a model.
If there is no candidate, reply with an empty list and say in the sentence that the profile is not clear yet."""


def key_of(tag: dict) -> str:
    return f"{tag['axis']}:{tag['id']}"


def stats_hash(entry: dict) -> str:
    """Hash of what the judge reads: when it changes, the stored summary is out of date."""
    payload = {"score": entry["score"], "answers": entry["answers"], "prompts": entry["prompts"],
               "cand": [(key_of(t), t["rel"], t["n"]) for t in entry.get("candidates") or []],
               "missing": [m["id"] for m in entry.get("missing") or []]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:12]


def build_prompt(config: str, entry: dict) -> str:
    cands = entry.get("candidates") or []
    lines = "\n".join(f"- {key_of(t)} ({t['label']}): {'+' if t['rel'] > 0 else ''}{t['rel']} ({t['kind']}, {t['n']} answers)"
                      for t in cands) or "(none)"
    missing = ", ".join(m["id"] for m in entry.get("missing") or []) or "none"
    return PROMPT.format(model=config.replace("|", " via ") if not config.endswith("|direct") else config[:-7],
                         score=entry["score"], answers=entry["answers"], prompts=entry["prompts"], missing=missing,
                         candidates=lines, chars=MAX_CHARS, max_tags=MAX_TAGS)


def parse_reply(text: str, entry: dict) -> dict:
    """{summary, tags: [candidate keys]} from the judge's reply; raises ValueError when it cannot be used."""
    obj = _json_object(text)
    if not obj or not isinstance(obj.get("summary"), str) or not obj["summary"].strip():
        raise ValueError("the judge did not return a summary")
    allowed = {key_of(t) for t in entry.get("candidates") or []}
    tags = []
    for k in obj.get("tags") if isinstance(obj.get("tags"), list) else []:
        if isinstance(k, str) and k in allowed and k not in tags:  # a tag that is not a computed candidate is dropped
            tags.append(k)
    summary = " ".join(obj["summary"].split())
    return {"summary": summary[:MAX_CHARS].rstrip(), "tags": tags[:MAX_TAGS]}


def _out(row: dict, entry: dict, label: str) -> dict:
    by_key = {key_of(t): t for t in entry.get("candidates") or []}
    return {"text": row["summary"], "tags": [by_key[k] for k in json.loads(row["tags_json"]) if k in by_key],
            "judge": row["judge"], "judge_label": label, "created_at": row["created_at"],
            "cost_usd": row["cost_usd"]}


def fresh_summaries(db: DB, configs: dict[str, dict], s: Settings | None = None) -> dict[str, dict]:
    """{config: summary} for the models whose stored summary was written from the current statistics."""
    rows = {r["config"]: r for r in db.query("SELECT * FROM model_summaries")}
    out = {}
    for config, entry in configs.items():
        r = rows.get(config)
        if r and r["stats_hash"] == stats_hash(entry):
            out[config] = _out(r, entry, r["judge"])
    return out


async def summarize(db: DB, s: Settings, config: str, entry: dict, judge_id: str | None) -> dict:
    """Writes and stores the profile of one model. Raises JudgeError (409: refused, nothing paid)."""
    cfg = load_judges(s)
    judge = get_judge(s, judge_id or cfg["default"])
    if judge is None:
        raise JudgeError(f"unknown judge: {judge_id}", 400)
    if why := judge_ready(judge):
        raise JudgeError(why, 409)
    model = config.split("|")[0]
    if same_family(judge, model):
        raise JudgeError("this judge is of the same family as the model: pick another judge", 409)
    if config in _busy:
        raise JudgeError("this model is already being summarized", 409)
    _busy.add(config)
    try:
        text, t_in, t_out = await call_api(judge, build_prompt(config, entry), cfg, cfg["timeout"])
        try:
            parsed = parse_reply(text, entry)
        except ValueError as e:
            raise JudgeError(f"{e}. Start of the reply: {text[:200]}") from None
        db.execute(
            "INSERT OR REPLACE INTO model_summaries (config, judge, stats_hash, created_at, summary, tags_json,"
            " tokens_in, tokens_out, cost_usd) VALUES (?,?,?,?,?,?,?,?,?)",
            (config, judge["id"], stats_hash(entry), datetime.now().isoformat(timespec="seconds"),
             parsed["summary"], json.dumps(parsed["tags"]), t_in, t_out, round(cost_usd(judge, t_in, t_out), 6)))
    finally:
        _busy.discard(config)
    row = db.one("SELECT * FROM model_summaries WHERE config=?", (config,))
    return _out(row, entry, judge.get("label", judge["id"]))
