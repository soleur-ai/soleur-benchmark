"""Compare > Leaderboard (app/api/leaderboard.py): how a model's score is computed from the AI judge grades.
The app is imported inside the tests, not at collection: importing it creates its settings and database, which the
end-to-end tests must set up first (their own DATA_DIR)."""
import importlib

import pytest


def cloud():
    """app/cloud.py, whose catalog readers the leaderboard reads through api/usage.py:cloud_providers."""
    return importlib.import_module("app.cloud")


_IDS = {"OpenRouter": "openrouter", "Scaleway": "scaleway"}


def by_label(labels: dict):
    """A fake cloud.provider_map from model id -> provider label (ids of the two real providers, None otherwise)."""
    return lambda s, provs=None: {m: (_IDS.get(label), label) for m, label in labels.items()}


@pytest.fixture
def L(monkeypatch):
    """The module, with no provider map and no Ollama model by default: the tests never read the config folder."""
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    mod = importlib.import_module("app.api.leaderboard")
    monkeypatch.setattr(cloud(), "provider_map", by_label({}))
    monkeypatch.setattr(cloud(), "providers", lambda s: [])
    monkeypatch.setattr(mod, "load_models", lambda s=None: [])
    return mod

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


def test_local_or_cloud_and_provider(L, monkeypatch):
    """AC12: an Ollama tag (name:tag) is local; a cloud id with ":" (OpenRouter variant, or listed by a provider) is
    not; memory data or an Ollama model of this PC wins. Every fixture run has vram_mb / ram_model_mb None."""
    monkeypatch.setattr(cloud(), "provider_map", by_label({
        "vendor/model-x:tee": "OpenRouter", "mistral-small-3.2-24b-instruct-2506": "Scaleway"}))
    ids = ["vendor/model-x:tee", "mistral-small-3.2-24b-instruct-2506", "qwen3.5:9b", "hf.co/x/y:Q4",
           "huihui_ai/x:8b", "x/y:thinking"]
    es = {e["model"]: e for e in L._entries([run(m, "p1", {"a": grade(4)}) for m in ids], "a", PROMPTS)}
    assert (es["vendor/model-x:tee"]["local"], es["vendor/model-x:tee"]["provider"]) == (False, "OpenRouter")
    assert (es["mistral-small-3.2-24b-instruct-2506"]["local"],
            es["mistral-small-3.2-24b-instruct-2506"]["provider"]) == (False, "Scaleway")
    assert es["qwen3.5:9b"]["local"] and es["hf.co/x/y:Q4"]["local"] and es["huihui_ai/x:8b"]["local"]
    assert es["qwen3.5:9b"]["provider"] is None
    assert es["x/y:thinking"]["local"] is False  # OpenRouter variant tag, even unknown to this PC
    with_vram = {**run("x/y:thinking", "p1", {"a": grade(4)}), "vram_mb": 5000}
    assert L._entries([with_vram], "a", PROMPTS)[0]["local"] is True
    monkeypatch.setattr(L, "load_models", lambda s=None: [{"id": "x/y:thinking", "api": "ollama"},
                                                          {"id": "x/y:free", "api": "openai"}])
    es = {e["model"]: e for e in L._entries([run(m, "p1", {"a": grade(4)}) for m in ("x/y:thinking", "x/y:free")],
                                            "a", PROMPTS)}
    assert es["x/y:thinking"]["local"] is True  # an Ollama model of this PC
    assert es["x/y:free"]["local"] is False  # configured here, but not an Ollama model


def test_provider_id_and_unknown_openrouter_variant(L, monkeypatch):
    """Each row carries the provider id beside its label (the UI tests the id, never the label). A vendor/model:<word>
    id unknown to this PC is an OpenRouter variant whatever the word (OpenRouter adds new ones): not local. A
    namespaced Ollama tag (size, quantization, latest) stays local."""
    monkeypatch.setattr(cloud(), "providers", lambda s: [{"id": "openrouter", "label": "OpenRouter", "models": []},
                                                         {"id": "scaleway", "label": "Scaleway", "models": []}])
    monkeypatch.setattr(cloud(), "provider_map", by_label({
        "vendor/model-x": "OpenRouter", "mistral-small": "Scaleway", "custom": "Elsewhere"}))
    ids = ["vendor/model-x", "mistral-small", "custom", "vendor/model-y:fast", "team/model:7b", "team/model:latest",
           "team/model:q4_K_M"]
    es = {e["model"]: e for e in L._entries([run(m, "p1", {"a": grade(4)}) for m in ids], "a", PROMPTS)}
    assert (es["vendor/model-x"]["provider"], es["vendor/model-x"]["provider_id"]) == ("OpenRouter", "openrouter")
    assert es["mistral-small"]["provider_id"] == "scaleway"
    assert (es["custom"]["provider"], es["custom"]["provider_id"]) == ("Elsewhere", None)  # models.yaml label only
    assert es["vendor/model-y:fast"]["local"] is False and es["vendor/model-y:fast"]["provider_id"] is None
    assert es["team/model:7b"]["local"] and es["team/model:latest"]["local"] and es["team/model:q4_K_M"]["local"]
