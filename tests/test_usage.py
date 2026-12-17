"""Usage tab (app/api/usage.py): tokens and cloud costs of this PC and of the team, counted once each."""
from app.db import DB


class FakeShare:
    def __init__(self, files):
        self._files = files

    def files(self):
        return self._files


def test_usage_counts_this_pc_and_the_team_once(tmp_path, monkeypatch):
    from app.api import usage as U  # imported here: app.state must not load before the e2e tests set it up
    db = DB(tmp_path / "bench.sqlite")
    db.execute("INSERT INTO campaigns (id, name, created_at, status, prompts_version, config_json, share_file) "
               "VALUES (1, 'mine', '2026-12-04', 'done', 'v', '{}', 'resultats/20261204_pc-me_c1.json')")
    for st, tin, tout, cost in (("success", 1000, 500, 0.01), ("error", 200, 0, 0.002), ("cancelled", 999, 999, 9)):
        db.execute("INSERT INTO runs (campaign_id, model, harness, prompt_id, domain, repetition, status, tokens_in,"
                   " tokens_out, cost_usd) VALUES (1, 'paid-model', 'direct', 'p', 'd', 1, ?, ?, ?, ?)", (st, tin, tout, cost))
    db.execute("INSERT INTO judgments (run_id, judge, mode, created_at, verdict, scores_json, issues_json, tokens_in,"
               " tokens_out, cost_usd) VALUES (1, 'glm-5.3', 'api', '2026-12-04', 'pass', '[]', '[]', 3000, 100, 0.05)")
    run = {"model": "gemma4:e4b", "harness": "direct", "tokens_in": 100, "tokens_out": 50, "cost_usd": 0,
           "judgments": [{"verdict": "pass", "tokens_in": 10, "tokens_out": 5, "cost_usd": 0.001, "scores": []}]}
    files = [
        # this PC's own campaign, already shared: counted from the database, not twice
        {"file": "20261204_pc-me_c1.json", "pc": "pc-me", "author": "me", "runs": [run] * 5},
        # another PC's campaign, shared twice: only the latest file counts
        {"file": "20261203_1000_pc-b_c4.json", "pc": "pc-b", "author": "bob", "runs": [run] * 9},
        {"file": "20261203_1200_pc-b_c4.json", "pc": "pc-b", "author": "bob", "runs": [run, run],
         "failures": [{"model": "gemma4:e4b", "harness": "direct", "tokens_in": 40, "tokens_out": "x", "cost_usd": -3}]},
    ]
    monkeypatch.setattr(U, "db", db)
    monkeypatch.setattr(U, "share", FakeShare(files))
    monkeypatch.setattr(U, "author", lambda: "me")
    monkeypatch.setattr(U, "pc_name", lambda: "pc-me")
    d = U.usage()
    t = d["total"]
    assert t["runs"] == 2 + 3 and t["errors"] == 2 and t["people"] == 2  # cancelled runs never count
    assert t["tokens"] == 1500 + 200 + 2 * 150 + 40 and t["judge_tokens"] == 3100 + 2 * 15
    assert round(t["total_cost"], 4) == round(0.01 + 0.002 + 0.05 + 2 * 0.001, 4)
    me, bob = (next(p for p in d["people"] if p["who"] == w) for w in ("me", "bob"))
    assert me["me"] and not bob["me"] and me["total_tokens"] > bob["total_tokens"] and bob["campaigns"] == 1
    paid = next(m for m in d["models"] if m["model"] == "paid-model")
    assert paid["paid"] and not next(m for m in d["models"] if m["model"] == "gemma4:e4b")["paid"]
    assert d["eur_to_usd"] == 1.15


_IDS = {"OpenRouter": "openrouter", "Scaleway": "scaleway"}


def by_label(labels: dict):
    """A fake cloud.provider_map from model id -> provider label (ids of the two real providers, None otherwise)."""
    return lambda s, provs=None: {m: (_IDS.get(label), label) for m, label in labels.items()}


def _usage_with(tmp_path, monkeypatch, runs):
    """/api/usage over a database holding `runs` (model, cost), no shared file."""
    from app.api import usage as U
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    db = DB(tmp_path / "bench.sqlite")
    db.execute("INSERT INTO campaigns (id, name, created_at, status, prompts_version, config_json) "
               "VALUES (1, 'c', '2026-12-17', 'done', 'v', '{}')")
    for model, cost in runs:
        db.execute("INSERT INTO runs (campaign_id, model, harness, prompt_id, domain, repetition, status, tokens_in,"
                   " tokens_out, cost_usd) VALUES (1, ?, 'direct', 'p', 'd', 1, 'success', 100, 50, ?)", (model, cost))
    monkeypatch.setattr(U, "db", db)
    monkeypatch.setattr(U, "share", FakeShare([]))
    monkeypatch.setattr(U, "author", lambda: "me")
    monkeypatch.setattr(U, "pc_name", lambda: "pc-me")
    return U


def test_usage_provider_per_model(tmp_path, monkeypatch):
    """AC11: each model row carries its provider label (None when unknown); the € rate is still returned. The catalog
    and the provider map are faked: the test never reads the config folder."""
    runs = [("vendor/model-x", 0.01), ("vendor/unpriced", 0), ("mistral-small", 0.02), ("mystery-paid", 0.03),
            ("gemma4:e4b", 0)]
    U = _usage_with(tmp_path, monkeypatch, runs)
    monkeypatch.setattr(U.cloud, "providers", lambda s: [
        {"id": "scaleway", "label": "Scaleway", "eur_to_usd": 1.15, "models": [{"id": "mistral-small"}]},
        {"id": "openrouter", "label": "OpenRouter", "models": [{"id": "vendor/model-x"}]}])
    monkeypatch.setattr(U.cloud, "provider_map", by_label({
        "vendor/model-x": "OpenRouter", "vendor/unpriced": "OpenRouter", "mistral-small": "Scaleway"}))
    d = U.usage()
    ms = {m["model"]: m for m in d["models"]}
    assert ms["vendor/model-x"]["provider"] == "OpenRouter" and ms["vendor/model-x"]["paid"]
    assert ms["mistral-small"]["provider"] == "Scaleway"
    assert ms["mystery-paid"]["provider"] is None and ms["mystery-paid"]["cloud"]  # paid, provider unknown
    unpriced = ms["vendor/unpriced"]
    assert unpriced["provider"] == "OpenRouter" and unpriced["cloud"] and not unpriced["paid"]  # price unknown
    assert ms["gemma4:e4b"]["provider"] is None and not ms["gemma4:e4b"]["cloud"]
    assert d["eur_to_usd"] == 1.15  # OpenRouter has no rate: Scaleway's is kept


def test_usage_cost_by_provider(tmp_path, monkeypatch):
    """total.by_provider: the run cost of each provider, highest first, so an agent reads it without redoing the
    rule of the Usage tab: a paid model of an unknown provider counts under provider None (shown "Cloud"), models
    at $0 are left out, the AI judge cost stays apart (total.judge_cost). Rows carry the provider id too."""
    runs = [("vendor/model-x", 0.01), ("vendor/model-y", 0.02), ("mistral-small", 0.005), ("mystery-paid", 0.04),
            ("vendor/unpriced", 0), ("gemma4:e4b", 0)]
    U = _usage_with(tmp_path, monkeypatch, runs)
    monkeypatch.setattr(U.cloud, "providers", lambda s: [
        {"id": "scaleway", "label": "Scaleway", "eur_to_usd": 1.15, "models": [{"id": "mistral-small"}]},
        {"id": "openrouter", "label": "OpenRouter", "models": [{"id": "vendor/model-x"}]}])
    monkeypatch.setattr(U.cloud, "provider_map", by_label({
        "vendor/model-x": "OpenRouter", "vendor/model-y": "OpenRouter", "vendor/unpriced": "OpenRouter",
        "mistral-small": "Scaleway"}))
    d = U.usage()
    assert d["total"]["by_provider"] == [
        {"provider": None, "provider_id": None, "cost": 0.04},
        {"provider": "OpenRouter", "provider_id": "openrouter", "cost": 0.03},
        {"provider": "Scaleway", "provider_id": "scaleway", "cost": 0.005}]
    assert round(sum(p["cost"] for p in d["total"]["by_provider"]), 6) == d["total"]["cost"]
    ms = {m["model"]: m for m in d["models"]}
    assert ms["vendor/model-x"]["provider_id"] == "openrouter" and ms["mystery-paid"]["provider_id"] is None


def test_usage_reads_catalog_through_providers(tmp_path, monkeypatch):
    """Guard 1 row 4: /api/usage reads config/cloud-catalog.yaml only through cloud.providers(): a fake providers()
    changes the rate and the cloud ids it reports (settings point to an empty folder: a direct read finds nothing)."""
    from dataclasses import replace
    from app.config import get_settings
    U = _usage_with(tmp_path, monkeypatch, [("guard-x", 0)])
    monkeypatch.setattr(U, "settings", replace(get_settings(), config_dir=tmp_path, data_dir=tmp_path))
    monkeypatch.setattr(U.cloud, "providers", lambda s: [
        {"id": "guard", "label": "Guard", "eur_to_usd": 2.0, "models": [{"id": "guard-x"}]}])
    d = U.usage()
    m = next(m for m in d["models"] if m["model"] == "guard-x")
    assert d["eur_to_usd"] == 2.0
    assert m["cloud"] and m["provider"] == "Guard"
