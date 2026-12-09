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


def _client(tmp_path, monkeypatch, key="secret-test", live=None):
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    monkeypatch.setenv("SCW_BASE_URL", "")
    if key:
        monkeypatch.setenv("SCW_SECRET_KEY", key)
    else:
        monkeypatch.delenv("SCW_SECRET_KEY", raising=False)
    cloud._live_cache.clear()
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append((url, headers))
        if live is None:
            return httpx.Response(401, request=httpx.Request("GET", url))
        return httpx.Response(200, json={"data": [{"id": i} for i in live]}, request=httpx.Request("GET", url))
    monkeypatch.setattr(cloud.httpx, "get", fake_get)
    s = replace(get_settings(), data_dir=tmp_path)
    app = FastAPI()
    app.include_router(cloud.make_router(s, lambda: ["mistral-medium-3.5-128b"]))
    return TestClient(app), s, calls


def test_search_catalog_without_key(tmp_path, monkeypatch):
    c, _, calls = _client(tmp_path, monkeypatch, key=None)
    r = c.get("/api/cloud/search", params={"q": "qwen 235"}).json()
    assert [i["id"] for i in r["items"]] == ["qwen3-235b-a22b-instruct-2507"]
    assert r["providers"][0]["key"] is False and r["items"][0]["live"] is None
    assert calls == []  # pas de clé : aucun appel à Scaleway


def test_search_live_list_and_add_remove(tmp_path, monkeypatch):
    c, s, calls = _client(tmp_path, monkeypatch, live=["gpt-oss-120b", "nouveau-modele-1b", "bge-multilingual-gemma2"])
    r = c.get("/api/cloud/search").json()
    ids = {i["id"]: i for i in r["items"]}
    assert ids["nouveau-modele-1b"]["live"] and not ids["nouveau-modele-1b"]["in_catalog"]
    assert "bge-multilingual-gemma2" not in ids  # modèle d'embeddings écarté
    assert ids["llama-3.3-70b-instruct"]["live"] is False
    assert ids["mistral-medium-3.5-128b"]["default"]
    assert calls[0] == ("https://api.scaleway.ai/v1/models", {"Authorization": "Bearer secret-test"})
    assert c.post("/api/cloud/add", json={"id": "gpt-oss-120b"}).status_code == 200
    assert c.post("/api/cloud/add", json={"id": "nouveau-modele-1b"}).status_code == 200
    assert c.post("/api/cloud/add", json={"id": "pas-chez-scaleway"}).status_code == 400
    assert c.post("/api/cloud/add", json={"id": "../../etc"}).status_code == 400
    ms = {m["id"]: m for m in load_models(s)}
    assert ms["gpt-oss-120b"]["api_key"] == "secret-test" and ms["nouveau-modele-1b"]["price_unknown"]
    assert "secret-test" not in (tmp_path / "cloud-models.json").read_text()  # la clé n'est jamais écrite
    c.post("/api/cloud/remove", json={"id": "nouveau-modele-1b"})
    assert "nouveau-modele-1b" not in {m["id"] for m in load_models(s)}


def test_live_error_falls_back_to_catalog(tmp_path, monkeypatch):
    c, _, _ = _client(tmp_path, monkeypatch, live=None)  # 401
    r = c.get("/api/cloud/search", params={"q": "mistral"}).json()
    assert r["providers"][0]["error"] == "clé refusée (401)" and r["items"]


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
