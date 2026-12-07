"""AI judge profile of a model (app/model_summary.py): it may only pick tags among the computed candidates, its reply is
untrusted, and a summary written from other statistics is out of date."""
import asyncio

import pytest

from app import model_summary as ms
from app.config import get_settings
from app.db import DB
from app.judge import JudgeError
from app.strengths import compute

SKILLS = [{"id": "factual_accuracy", "label": "Facts"}]


def entry():
    runs = []
    for i in range(4):
        runs += [{"config": "A|direct", "prompt_id": f"e{i}", "domain": "engineering", "judge": {"scores": {"factual_accuracy": 5}}},
                 {"config": "B|direct", "prompt_id": f"e{i}", "domain": "engineering", "judge": {"scores": {"factual_accuracy": 3}}},
                 {"config": "A|direct", "prompt_id": f"f{i}", "domain": "finance", "judge": {"scores": {"factual_accuracy": 2}}},
                 {"config": "B|direct", "prompt_id": f"f{i}", "domain": "finance", "judge": {"scores": {"factual_accuracy": 4}}}]
    return compute(runs, ["engineering", "finance"], SKILLS)["A|direct"]


def test_only_computed_candidates_are_kept():
    e = entry()
    keys = [ms.key_of(t) for t in e["candidates"]]
    assert "domain:engineering" in keys
    reply = '{"summary": "Great at engineering.", "tags": ["domain:engineering", "domain:legal", "made:up", 3]}'
    assert ms.parse_reply(reply, e)["tags"] == ["domain:engineering"]  # invented tags are dropped


def test_summary_is_cut_and_cleaned_and_a_reply_without_summary_is_refused():
    e = entry()
    out = ms.parse_reply('```json\n{"summary": "' + "word  " * 100 + '", "tags": []}\n```', e)
    assert len(out["summary"]) <= ms.MAX_CHARS and "  " not in out["summary"]
    with pytest.raises(ValueError):
        ms.parse_reply('{"tags": []}', e)
    with pytest.raises(ValueError):
        ms.parse_reply("no json here", e)


def test_prompt_only_contains_computed_numbers():
    p = ms.build_prompt("A|direct", entry())
    assert "domain:engineering" in p and "Departments NOT evaluated" in p and "A\n" in p


def test_hash_changes_with_the_statistics():
    e = entry()
    h = ms.stats_hash(e)
    assert ms.stats_hash({**e, "answers": e["answers"] + 1}) != h
    assert ms.stats_hash(dict(e)) == h


def test_summarize_stores_and_goes_stale(tmp_path, monkeypatch):
    s = get_settings()
    db = DB(tmp_path / "bench.sqlite")
    judge = {"id": "judge-x", "label": "Judge X", "families": ["zzz"], "base_url": "http://x", "price_in_per_mtok": 1,
             "price_out_per_mtok": 1}
    monkeypatch.setattr(ms, "load_judges", lambda s: {"default": "judge-x", "temperature": 0, "max_tokens": 10, "timeout": 5, "judges": [judge]})
    monkeypatch.setattr(ms, "get_judge", lambda s, jid: judge if jid == "judge-x" else None)

    async def fake(j, prompt, cfg, timeout):
        return '{"summary": "Strong in engineering, weak in finance.", "tags": ["domain:engineering"]}', 100, 20

    monkeypatch.setattr(ms, "call_api", fake)
    e = entry()
    out = asyncio.run(ms.summarize(db, s, "A|direct", e, None))
    assert out["text"].startswith("Strong") and [t["id"] for t in out["tags"]] == ["engineering"]
    assert "A|direct" in ms.fresh_summaries(db, {"A|direct": e})
    assert ms.fresh_summaries(db, {"A|direct": {**e, "answers": 999}}) == {}  # new grades: out of date


def test_same_family_judge_is_refused(tmp_path, monkeypatch):
    s = get_settings()
    db = DB(tmp_path / "bench.sqlite")
    judge = {"id": "glm-x", "families": ["glm"], "base_url": "http://x"}
    monkeypatch.setattr(ms, "load_judges", lambda s: {"default": "glm-x", "temperature": 0, "max_tokens": 10, "timeout": 5, "judges": [judge]})
    monkeypatch.setattr(ms, "get_judge", lambda s, jid: judge)
    with pytest.raises(JudgeError) as ei:
        asyncio.run(ms.summarize(db, s, "glm-5|direct", entry(), None))
    assert ei.value.status == 409
