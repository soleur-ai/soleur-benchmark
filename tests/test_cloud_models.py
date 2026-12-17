"""Modèles en ligne (API payante) : cachés sans clé, et la clé ne va jamais au harnais."""
from app.config import get_settings, load_models
from app import runner


def test_cloud_models_hidden_without_key(monkeypatch):
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    monkeypatch.delenv("SCW_SECRET_KEY", raising=False)
    assert not [m for m in load_models(get_settings()) if m.get("provider") == "Scaleway"]
    monkeypatch.setenv("SCW_SECRET_KEY", "  ")
    assert not [m for m in load_models(get_settings()) if m.get("provider") == "Scaleway"]


def test_cloud_models_shown_with_key(monkeypatch):
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    monkeypatch.setenv("SCW_SECRET_KEY", "secret-test")
    cloud = [m for m in load_models(get_settings()) if m.get("provider") == "Scaleway"]
    assert "mistral-medium-3.5-128b" in [m["id"] for m in cloud]
    assert all(m["api"] == "openai" and m["api_key"] == "secret-test" and m["base_url"] == "https://api.scaleway.ai/v1"
               for m in cloud)


def test_harness_never_gets_real_key():
    src = open(runner.__file__, encoding="utf-8").read()
    assert '"OPENAI_API_KEY": "x"' in src and "model.get(\"api_key\") or \"x\"" not in src


def test_project_url_from_env(monkeypatch):
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    monkeypatch.setenv("SCW_SECRET_KEY", "secret-test")
    monkeypatch.setenv("SCW_BASE_URL", "")  # vide dans .env -> adresse générique
    m = next(m for m in load_models(get_settings()) if m["id"] == "mistral-medium-3.5-128b")
    assert m["base_url"] == "https://api.scaleway.ai/v1" and int(m["max_tokens"]) == 16384
    monkeypatch.setenv("SCW_BASE_URL", "https://api.scaleway.ai/projet-1/v1")
    m = next(m for m in load_models(get_settings()) if m["id"] == "mistral-medium-3.5-128b")
    assert m["base_url"] == "https://api.scaleway.ai/projet-1/v1"


# --- Barre de recherche Scaleway (app/cloud.py) -------------------------------------------------
from dataclasses import replace

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import cloud


SCW = "https://api.scaleway.ai/v1/models"
OR = "https://openrouter.ai/api/v1/models"


def _client(tmp_path, monkeypatch, key="secret-test", live=None, or_live=None, or_down=False):
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    monkeypatch.setenv("SCW_BASE_URL", "")
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    if key:
        monkeypatch.setenv("SCW_SECRET_KEY", key)
    else:
        monkeypatch.delenv("SCW_SECRET_KEY", raising=False)
    cloud._live_cache.clear()
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append((url, headers))
        if url == SCW:
            if live is None:
                return httpx.Response(401, request=httpx.Request("GET", url))
            return httpx.Response(200, json={"data": [{"id": i} for i in live]}, request=httpx.Request("GET", url))
        if url == OR:
            if or_down:
                raise httpx.ConnectError("down", request=httpx.Request("GET", url))
            return httpx.Response(200, json={"data": or_live or []}, request=httpx.Request("GET", url))
        raise AssertionError(f"request to an unrouted URL: {url}")
    monkeypatch.setattr(cloud.httpx, "get", fake_get)
    s = replace(get_settings(), data_dir=tmp_path)
    app = FastAPI()
    app.include_router(cloud.make_router(s, lambda: ["mistral-medium-3.5-128b"]))
    return TestClient(app), s, calls


LIVE_X = {"id": "vendor/live-x", "name": "Live X", "context_length": 32000,
          "pricing": {"prompt": "0.000001", "completion": "0.000002"},
          "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
          "endpoints": ["/api/v1/chat/completions"]}


def test_search_catalog_without_key(tmp_path, monkeypatch):
    """AC2: no key at all. Scaleway is not called; OpenRouter's public list is fetched once, without Authorization."""
    c, _, calls = _client(tmp_path, monkeypatch, key=None, or_live=[LIVE_X])
    r = c.get("/api/cloud/search", params={"q": "qwen 235"}).json()
    assert [i["id"] for i in r["items"]] == ["qwen3-235b-a22b-instruct-2507"]
    st = {p["provider_id"]: p for p in r["providers"]}
    assert set(st) == {"scaleway", "openrouter"}
    assert st["scaleway"]["key"] is False and st["scaleway"]["live"] is False and r["items"][0]["live"] is None
    assert st["openrouter"]["key"] is False and st["openrouter"]["live"] is True
    r = c.get("/api/cloud/search", params={"q": "live-x"}).json()
    item = next(i for i in r["items"] if i["id"] == "vendor/live-x")
    assert item["live"] is True and item["provider"] == "openrouter" and not item["in_catalog"]
    assert (item["price_in"], item["price_out"], item["label"]) == (1.0, 2.0, "Live X")
    kimi = c.get("/api/cloud/search", params={"q": "kimi"}).json()["items"]
    assert kimi and kimi[0]["price_in"] == 0.65 and kimi[0]["provider_label"] == "OpenRouter"
    urls = [u for u, _ in calls]
    assert urls.count(OR) == 1 and SCW not in urls  # cached after the first search
    assert all(not h for _, h in calls)  # no Authorization header on any request


def test_search_live_list_and_add_remove(tmp_path, monkeypatch):
    c, s, calls = _client(tmp_path, monkeypatch, live=["gpt-oss-120b", "nouveau-modele-1b", "bge-multilingual-gemma2"])
    r = c.get("/api/cloud/search").json()
    ids = {i["id"]: i for i in r["items"]}
    assert ids["nouveau-modele-1b"]["live"] and not ids["nouveau-modele-1b"]["in_catalog"]
    assert "bge-multilingual-gemma2" not in ids  # modèle d'embeddings écarté
    assert ids["llama-3.3-70b-instruct"]["live"] is False
    assert ids["mistral-medium-3.5-128b"]["default"]
    assert calls[0] == (SCW, {"Authorization": "Bearer secret-test"})
    assert c.post("/api/cloud/add", json={"id": "gpt-oss-120b"}).status_code == 422  # provider required
    assert c.post("/api/cloud/add", json={"provider": "scaleway", "id": "gpt-oss-120b"}).status_code == 200
    assert c.post("/api/cloud/add", json={"provider": "scaleway", "id": "nouveau-modele-1b"}).status_code == 200
    assert c.post("/api/cloud/add", json={"provider": "scaleway", "id": "pas-chez-scaleway"}).status_code == 400
    assert c.post("/api/cloud/add", json={"provider": "scaleway", "id": "../../etc"}).status_code == 400
    ms = {m["id"]: m for m in load_models(s)}
    assert ms["gpt-oss-120b"]["api_key"] == "secret-test" and ms["nouveau-modele-1b"]["price_unknown"]
    assert "secret-test" not in (tmp_path / "cloud-models.json").read_text()  # la clé n'est jamais écrite
    c.post("/api/cloud/remove", json={"provider": "scaleway", "id": "nouveau-modele-1b"})
    assert "nouveau-modele-1b" not in {m["id"] for m in load_models(s)}


def test_live_error_falls_back_to_catalog(tmp_path, monkeypatch):
    c, _, _ = _client(tmp_path, monkeypatch, live=None)  # 401
    r = c.get("/api/cloud/search", params={"q": "mistral"}).json()
    assert r["providers"][0]["error"] == "clé refusée (401)" and r["items"]
    assert r["providers"][0]["provider_id"] == "scaleway"  # Scaleway stays the first provider


def test_per_model_settings_override_the_provider():
    """config/cloud-catalog.yaml: max_tokens and reasoning_effort of one model (GLM 5.3 never answered eng-landing
    without reasoning_effort low); the others keep the provider's max_tokens and send no reasoning_effort."""
    from app.cloud import to_model
    p = {"id": "scaleway", "label": "Scaleway", "key_env": "K", "base_url": "u", "max_tokens": 16384}
    m = to_model(p, {"id": "glm", "max_tokens": 24576, "reasoning_effort": "low"})
    assert m["max_tokens"] == 24576 and m["reasoning_effort"] == "low"
    m = to_model(p, {"id": "other"})
    assert m["max_tokens"] == 16384 and "reasoning_effort" not in m
    glm = next(e for e in cloud.providers(get_settings())[0]["models"] if e["id"] == "glm-5.3")
    assert glm["reasoning_effort"] == "low"


# --- Guard 1: no model id listed by two catalog entries ------------------------------------------------------------
import logging


def test_catalog_ids_unique():
    """CI gate over the REAL catalog (CONFIG_DIR): every model id appears once across all providers."""
    import yaml
    data = yaml.safe_load((get_settings().config_dir / "cloud-catalog.yaml").read_text(encoding="utf-8"))
    ids = [m["id"] for p in data["providers"] for m in p.get("models") or []]
    assert sorted({i for i in ids if ids.count(i) > 1}) == []


def test_real_catalog_loads_without_warning(caplog):
    cloud._warned.clear()
    with caplog.at_level(logging.WARNING, logger="app.cloud"):
        provs = cloud.providers(get_settings())
    assert [p["id"] for p in provs][:2] == ["scaleway", "openrouter"]
    assert not [r for r in caplog.records if r.name == "app.cloud"]


def test_duplicate_id_dropped(tmp_path, caplog):
    (tmp_path / "cloud-catalog.yaml").write_text(
        "providers:\n"
        "  - {id: a, label: A, key_env: KA, base_url: 'https://a.test/v1', models: [{id: m1, label: first}]}\n"
        "  - {id: b, label: B, key_env: KB, base_url: 'https://b.test/v1',\n"
        "     models: [{id: m2, label: ok}, {id: m1, label: second}, {id: m2, label: again}]}\n", encoding="utf-8")
    s = replace(get_settings(), config_dir=tmp_path)
    cloud._warned.clear()
    with caplog.at_level(logging.WARNING, logger="app.cloud"):
        provs = cloud.providers(s)
        cloud.providers(s)  # one warning per catalog load, not per call
    a, b = provs
    assert [m["label"] for m in a["models"]] == ["first"] and [m["label"] for m in b["models"]] == ["ok"]
    msgs = [r.getMessage() for r in caplog.records if r.name == "app.cloud"]
    assert len(msgs) == 2 and all("listed twice" in m for m in msgs)
    assert cloud.provider_labels(s)["m1"] == "A"
