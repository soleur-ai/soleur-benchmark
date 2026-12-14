"""Version of each benchmark prompt (app/config.py): adding or editing one prompt never makes the answers to the
other prompts out of date; campaigns made before per-prompt versions are recognised through
prompts/legacy-versions.yaml."""
import yaml

from app.config import (ROOT, campaign_current, effective_version, is_current, load_prompts, prompt_versions,
                        run_prompt_version)

CTX = "context"
A = {"id": "a", "prompt": "Write A."}
B = {"id": "b", "prompt": "Write B."}
C = {"id": "c", "prompt": "Improve {{previous_output}}", "depends_on": "a"}


def test_a_prompt_version_ignores_the_other_prompts_but_follows_its_chain():
    v = prompt_versions(CTX, [A, B, C])
    assert len(set(v.values())) == 3
    assert prompt_versions(CTX, [A, C])["a"] == v["a"]  # B removed: A and C unchanged
    assert prompt_versions(CTX, [A, {**B, "prompt": "Other"}, C])["c"] == v["c"]  # B edited: C unchanged
    edited = prompt_versions(CTX, [{**A, "prompt": "Write A again."}, B, C])
    assert edited["a"] != v["a"] and edited["c"] != v["c"] and edited["b"] == v["b"]  # C gets A's answer
    assert prompt_versions("new context", [A, B, C])["b"] != v["b"]  # the context is sent with every prompt
    assert prompt_versions(CTX, [{"prompt": "Write A.", "id": "a"}, B, C]) == v  # key order does not matter


def pset_with(prompts, legacy=None):
    return {"version": "now", "versions": prompt_versions(CTX, prompts), "legacy": legacy or {}}


def test_answers_stay_current_when_another_prompt_is_added():
    before = pset_with([A, C])
    camp = {"prompts_version": "before", "config": {"prompts": ["a", "c"], "prompt_versions": before["versions"]}}
    after = pset_with([A, B, C])
    assert is_current(after, camp, "a") and is_current(after, camp, "c") and campaign_current(after, camp)
    assert effective_version(after, camp, "a") == "now"  # grouped with today's answers (Compare, leaderboard)
    changed = pset_with([{**A, "prompt": "New A."}, B, C])
    assert not is_current(changed, camp, "a") and not is_current(changed, camp, "c")
    assert effective_version(changed, camp, "a") == "before" and not campaign_current(changed, camp)
    assert not is_current(after, camp, "b")  # never ran


def test_old_campaigns_through_the_legacy_map_and_untrusted_shared_files():
    pset = pset_with([A, B], legacy={"g1": {"a": prompt_versions(CTX, [A])["a"], "b": "something else"}})
    old = {"prompts_version": "g1", "config_json": '{"prompts": ["a", "b"]}'}
    assert is_current(pset, old, "a") and not is_current(pset, old, "b") and not campaign_current(pset, old)
    assert run_prompt_version(pset, {"prompts_version": "unknown"}, "a") is None
    assert campaign_current(pset, {"prompts_version": "now"})  # same global version: same prompts
    for bad in (None, {}, {"config": "x"}, {"config_json": "{not json"}, {"config": {"prompt_versions": [1]}},
                {"prompts_version": 3, "config": {"prompts": [None]}}):
        assert not is_current(pset, bad, "a") and run_prompt_version(pset, bad, "a") is None


def test_campaigns_of_the_previous_benchmark_version_stay_current():
    """The 26 prompts of the benchmark before 14/12/2026 (version c509da1bf681) were not changed by the 18 prompts
    added that day: the answers of the team's campaigns stay comparable and can still be judged."""
    pset = load_prompts()
    legacy = yaml.safe_load((ROOT / "prompts" / "legacy-versions.yaml").read_text(encoding="utf-8"))["versions"]
    old = legacy["c509da1bf681"]
    assert len(old) == 26 and all(v == pset["versions"][pid] for pid, v in old.items())
    camp = {"prompts_version": "c509da1bf681", "config": {"prompts": list(old)}}
    assert campaign_current(pset, camp) and effective_version(pset, camp, "eng-sql") == pset["version"]
