"""Compare > Leaderboard (app/api/leaderboard.py): how a model's score is computed from the AI judge grades.
The app is imported inside the tests, not at collection: importing it creates its settings and database, which the
end-to-end tests must set up first (their own DATA_DIR)."""
import importlib

import pytest


@pytest.fixture
def L():
    return importlib.import_module("app.api.leaderboard")

PROMPTS = [{"id": "p1", "domain": "marketing"}, {"id": "p2", "domain": "marketing"}, {"id": "p3", "domain": "support"},
           {"id": "p4", "domain": "support"}]


def grade(score, verdict="partial", label="Judge A", **crit):
    return {"label": label, "verdict": verdict, "score": score, "scores": crit}


def run(model, pid, grades, harness="direct", cost=0.001):
    return {"model": model, "harness": harness, "prompt_id": pid, "grades": grades, "machine": "pc", "pc": "pc",
            "cost_usd": cost, "latency_s": 10.0, "vram_mb": None, "ram_model_mb": None}


def test_score_is_mean_of_prompt_means(L):
    # p1 answered twice (5 and 3 -> 4), p2 once (2): score = (4 + 2) / 2 = 3, not (5 + 3 + 2) / 3.
    runs = [run("m", "p1", {"a": grade(5)}), run("m", "p1", {"a": grade(3)}), run("m", "p2", {"a": grade(2)})]
    e = L._entries(runs, "a", PROMPTS)[0]
    assert e["raw_score"] == 3  # the ranking score is the adjusted one (app/strengths.py)
    assert e["prompts"] == 2 and e["graded"] == 3
    assert e["provisional"] is False  # 2 of 4 prompts: not under half


def test_judges_kept_apart_unless_all(L):
    runs = [run("m", "p1", {"a": grade(4), "b": grade(2, label="Judge B")})]
    assert L._entries(runs, "a", PROMPTS)[0]["raw_score"] == 4
    assert L._entries(runs, "b", PROMPTS)[0]["raw_score"] == 2
    assert L._entries(runs, L.ALL, PROMPTS)[0]["raw_score"] == 3
    assert L._entries(runs, "c", PROMPTS)[0]["score"] is None  # not graded by this judge: no rank


def test_ranking_puts_provisional_after_complete_models(L):
    runs = [run("small", "p1", {"a": grade(5)})]  # 1 prompt of 4: provisional, even with the best score
    runs += [run("big", p, {"a": grade(3)}) for p in ("p1", "p2", "p3")]
    es = L._entries(runs, "a", PROMPTS)
    assert [(e["model"], e["rank"], e["provisional"]) for e in es] == [("big", 1, False), ("small", 2, True)]


def test_departments_and_verdicts(L):
    runs = [run("m", "p1", {"a": grade(4, "pass")}), run("m", "p3", {"a": grade(2, "fail")})]
    e = L._entries(runs, "a", PROMPTS)[0]
    assert e["domains"] == {"marketing": 4, "support": 2}
    assert e["verdicts"] == {"pass": 1, "partial": 0, "fail": 1}


def test_agreement_between_two_judges(L):
    runs = [run("m", "p1", {"a": grade(4, "pass"), "b": grade(3, label="B")}),
            run("m", "p2", {"a": grade(2, "fail"), "b": grade(1, "fail", label="B")}),
            run("m", "p3", {"a": grade(5)})]  # graded by one judge only: not counted
    ag = L._agreement(runs, "a", "b")
    assert ag["n"] == 2 and ag["mean_diff"] == 1 and ag["corr"] == 1 and ag["same_verdict"] == 0.5


def test_entries_carry_the_adjusted_score_and_the_coverage(L):
    runs = [run("m", "p1", {"a": grade(4)}), run("o", "p1", {"a": grade(2)})]
    es = L._entries(runs, "a", PROMPTS)
    assert [e["model"] for e in es] == ["m", "o"]  # same order as the raw scores here
    for e in es:
        assert 1 <= e["score"] <= 5 and e["raw_score"] in (4, 2)
        assert isinstance(e["tags"], list) and isinstance(e["domain_gaps"], dict)
        assert {m["id"] for m in e["missing"]} >= {"support"}  # no answer graded in that department: "not evaluated"


def test_cost_per_accepted_task_counts_the_failed_answers_too(L):
    # 3 graded answers cost 0.01 + 0.02 + 0.03; only one is accepted ("pass"): 0.06 per accepted task, not 0.01.
    runs = [run("m", "p1", {"a": grade(5, "pass")}, cost=0.01), run("m", "p2", {"a": grade(3)}, cost=0.02),
            run("m", "p3", {"a": grade(1, "fail")}, cost=0.03)]
    e = L._entries(runs, "a", PROMPTS)[0]
    assert e["accepted"] == 1 and e["cost_per_accepted"] == pytest.approx(0.06)


def test_cost_per_accepted_task_needs_an_accepted_answer_and_every_judge_to_agree(L):
    none = L._entries([run("m", "p1", {"a": grade(3)})], "a", PROMPTS)[0]
    assert none["accepted"] == 0 and none["cost_per_accepted"] is None
    split = [run("m", "p1", {"a": grade(5, "pass"), "b": grade(3, "partial", label="B")}),
             run("m", "p2", {"a": grade(5, "pass"), "b": grade(5, "pass", label="B")})]
    e = L._entries(split, L.ALL, PROMPTS)[0]
    assert e["accepted"] == 1  # with both judges, an answer is accepted only if both said pass
    free = L._entries([run("m", "p1", {"a": grade(5, "pass")}, cost=0)], "a", PROMPTS)[0]
    assert free["accepted"] == 1 and free["cost_per_accepted"] is None  # price unknown or local: no cost shown
