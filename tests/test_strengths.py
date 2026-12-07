"""Strengths and weaknesses of the models (app/strengths.py): relative to the other models, with a noise guard."""
from app.strengths import MIN_RUNS, compute

SKILLS = [{"id": "factual_accuracy", "label": "Facts"}, {"id": "usability", "label": "Usable"}]
DOMAINS = ["engineering", "finance"]


def run(config, prompt, domain, facts, usable):
    return {"config": config, "prompt_id": prompt, "domain": domain,
            "judge": {"scores": {"factual_accuracy": facts, "usability": usable}}}


def data(n=MIN_RUNS + 1):
    out = []
    for i in range(n):
        # A: right facts everywhere, but weak in finance. B: the opposite on finance.
        out += [run("A", f"e{i}", "engineering", 5, 4), run("B", f"e{i}", "engineering", 3, 4),
                run("A", f"f{i}", "finance", 2, 2), run("B", f"f{i}", "finance", 4, 4)]
    return out


def test_gaps_are_relative_to_the_other_models():
    res = compute(data(), DOMAINS, SKILLS)
    assert res["A"]["domains"]["engineering"]["gap"] == 1  # mean of +2 (facts) and 0 (usability)
    assert res["A"]["domains"]["engineering"]["kind"] == "strength"
    assert res["A"]["domains"]["finance"]["kind"] == "weakness"
    assert res["B"]["domains"]["finance"]["gap"] == 2
    assert {t["id"] for t in res["A"]["tags"]} >= {"engineering", "finance"}


def test_good_in_one_domain_can_still_be_wrong_on_facts():
    # B is better on usability in finance but worse on facts in engineering: both are reported, on two axes.
    res = compute(data(), DOMAINS, SKILLS)
    assert res["B"]["skills"]["factual_accuracy"]["gap"] == 0  # +1 in finance, -1 in engineering... net
    assert res["B"]["domains"]["engineering"]["gap"] == -1


def test_no_tag_without_enough_answers():
    res = compute(data(1), DOMAINS, SKILLS)
    assert res["A"]["tags"] == []
    assert res["A"]["domains"]["engineering"]["kind"] is None


def test_a_task_nobody_else_did_is_ignored():
    res = compute([run("A", "x", "engineering", 5, 5)], DOMAINS, SKILLS)
    assert res["A"]["domains"] == {} and res["A"]["tags"] == []
