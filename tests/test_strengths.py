"""Strengths and weaknesses of the models (app/strengths.py): relative to the other models, then to the model's own
level, with a noise guard."""
from app.strengths import MIN_RUNS, compute

SKILLS = [{"id": "factual_accuracy", "label": "Facts"}, {"id": "usability", "label": "Usable"}]
DOMAINS = ["engineering", "finance"]


def run(config, prompt, domain, facts, usable):
    return {"config": config, "prompt_id": prompt, "domain": domain,
            "judge": {"scores": {"factual_accuracy": facts, "usability": usable}}}


def data(n=MIN_RUNS + 1):
    out = []
    for i in range(n):
        # A: better than B in engineering, worse in finance. B is the mirror image.
        out += [run("A", f"e{i}", "engineering", 5, 5), run("B", f"e{i}", "engineering", 3, 3),
                run("A", f"f{i}", "finance", 2, 2), run("B", f"f{i}", "finance", 4, 4)]
    return out


def test_gap_is_relative_to_the_other_models():
    res = compute(data(), DOMAINS, SKILLS)
    assert res["A"]["domains"]["engineering"]["gap"] == 2
    assert res["A"]["domains"]["finance"]["gap"] == -2
    assert res["B"]["domains"]["finance"]["gap"] == 2


def test_one_model_gets_both_strengths_and_weaknesses():
    res = compute(data(), DOMAINS, SKILLS)
    kinds = {t["id"]: t["kind"] for t in res["A"]["tags"]}
    assert kinds["engineering"] == "strength" and kinds["finance"] == "weakness"


def test_the_best_model_is_not_green_everywhere():
    # C is 1 point above the others on every task: its level is high, so only what stands out from it is tagged.
    rows = []
    for i in range(MIN_RUNS + 1):
        rows += [run("C", f"e{i}", "engineering", 5, 5), run("D", f"e{i}", "engineering", 4, 4),
                 run("C", f"f{i}", "finance", 5, 5), run("D", f"f{i}", "finance", 3, 3)]
    res = compute(rows, DOMAINS, SKILLS)
    assert res["C"]["level"] > 1 and res["C"]["domains"]["finance"]["gap"] == 2
    assert {t["id"]: t["kind"] for t in res["C"]["tags"]} == {"finance": "strength", "engineering": "weakness"}


def test_no_tag_without_enough_answers():
    res = compute(data(1), DOMAINS, SKILLS)
    assert res["A"]["tags"] == []
    assert res["A"]["domains"]["engineering"]["kind"] is None


def test_a_task_nobody_else_did_is_ignored():
    res = compute([run("A", "x", "engineering", 5, 5)], DOMAINS, SKILLS)
    assert res["A"]["domains"] == {} and res["A"]["tags"] == []


def test_a_model_graded_on_few_prompts_does_not_top_the_ranking():
    # E is graded on 2 prompts only and beats the others there; F beats them by a similar margin on 12 prompts.
    rows = []
    for i in range(2):
        rows += [run("E", f"e{i}", "engineering", 5, 5), run("F", f"e{i}", "engineering", 4.8, 4.8),
                 run("G", f"e{i}", "engineering", 4, 4)]
    for i in range(2, 12):
        rows += [run("F", f"e{i}", "engineering", 4.8, 4.8), run("G", f"e{i}", "engineering", 4, 4)]
    res = compute(rows, DOMAINS, SKILLS)
    assert res["E"]["adjusted_gap"] < res["E"]["level"]  # shrunk toward the mean
    assert res["F"]["score"] > res["E"]["score"]


def test_departments_without_enough_answers_are_listed_as_not_evaluated():
    res = compute(data(), DOMAINS + ["legal"], SKILLS)
    assert [m["id"] for m in res["A"]["missing"]] == ["legal"] and res["A"]["missing"][0]["n"] == 0
    res = compute(data(1), DOMAINS, SKILLS)
    assert {m["id"] for m in res["A"]["missing"]} == set(DOMAINS)  # 1 answer each: too few


def test_small_department_needs_only_as_many_answers_as_it_has_prompts():
    # Finance has 2 prompts: a model that answered both once is evaluated there, although 2 < MIN_RUNS.
    rows = [run(c, f"f{i}", "finance", s, s) for c, s in (("A", 5), ("B", 3)) for i in range(2)]
    res = compute(rows, ["finance"], SKILLS, {"finance": 2})
    assert res["A"]["missing"] == [] and res["A"]["domains"]["finance"]["ok"]
    res = compute(rows, ["finance"], SKILLS)  # size unknown: the usual MIN_RUNS applies
    assert res["A"]["missing"] == [{"id": "finance", "n": 2}] and not res["A"]["domains"]["finance"]["ok"]
