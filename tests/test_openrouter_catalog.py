"""OpenRouter review fixes: data_collection deny survives any entry extra_body, live-list cache and fetch limits,
one provider per model id, /api/cloud/remove 404, provider_id in /api/catalog. Every network call is faked.
Named to sort after test_e2e.py: it imports app.api.*."""
import json
import logging
import shutil
import socket
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import cloud
from app.config import ROOT, get_settings

OR = "https://openrouter.ai/api/v1/models"
DENY = {"provider": {"data_collection": "deny"}}
REC = {"id": "vendor/text-chat", "name": "Text chat", "context_length": 131072,
       "pricing": {"prompt": "0.0000001", "completion": "0.0000004"},
       "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
       "endpoints": ["/api/v1/chat/completions"]}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    real = socket.create_connection

    def guard(address, *a, **kw):
        if address[0] not in ("127.0.0.1", "localhost"):
            raise AssertionError(f"network call to {address[0]} in a test")
        return real(address, *a, **kw)
    monkeypatch.setattr(socket, "create_connection", guard)
    monkeypatch.setenv("CONFIG_DIR", str(ROOT / "config"))
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("SCW_SECRET_KEY", raising=False)
    monkeypatch.setenv("SCW_BASE_URL", "")
    monkeypatch.setattr(cloud, "_warned", set())
    cloud._live_cache.clear()
    yield
    cloud._live_cache.clear()


def _provider(pid="openrouter"):
    return next(p for p in cloud.providers(get_settings()) if p["id"] == pid)


def _fake_get(monkeypatch, responses):
    """httpx.get replaced: each call pops the next response (an httpx.Response or an exception to raise)."""
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append((url, headers))
        if url != OR:
            raise AssertionError(f"request to an unrouted URL: {url}")
        r = responses.pop(0) if len(responses) > 1 else responses[0]
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(cloud.httpx, "get", fake_get)
    return calls


def _ok(records=(REC,)):
    return httpx.Response(200, json={"data": list(records)}, request=httpx.Request("GET", OR))


def _down():
    return httpx.ConnectError("down", request=httpx.Request("GET", OR))


def _client(tmp_path, seed=None):
    s = replace(get_settings(), data_dir=tmp_path)
    if seed is not None:
        (tmp_path / "cloud-models.json").write_text(json.dumps(seed), encoding="utf-8")
    app = FastAPI()
    app.include_router(cloud.make_router(s, lambda: []))
    return TestClient(app), s


# --- data_collection deny cannot be dropped or overridden by an entry -------------------------------------------------

@pytest.mark.parametrize("entry_extra, expected", [
    ([{"provider": {"order": ["x"]}}], DENY),                                       # a list, not a mapping
    ("provider: x", DENY),                                                           # a string
    ({"provider": "openai", "seed": 7}, {**DENY, "seed": 7}),                       # non-mapping provider
    ({"provider": ["x"]}, DENY),
    ({"provider": {"data_collection": "allow", "order": ["x"]}},
     {"provider": {"data_collection": "deny", "order": ["x"]}}),                    # tries to allow collection
])
def test_entry_extra_body_never_drops_deny(caplog, entry_extra, expected):
    with caplog.at_level(logging.WARNING, logger="app.cloud"):
        m = cloud.to_model(_provider(), {"id": "vendor/a", "extra_body": entry_extra})
    assert m["extra_body"] == expected
    assert any("extra_body" in r.getMessage() for r in caplog.records)


def test_valid_entry_extra_body_is_deep_merged_without_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="app.cloud"):
        m = cloud.to_model(_provider(), {"id": "vendor/a", "extra_body": {"provider": {"order": ["x"]}, "seed": 1}})
    assert m["extra_body"] == {"provider": {"data_collection": "deny", "order": ["x"]}, "seed": 1}
    assert not caplog.records


def test_malformed_provider_extra_body_fails_toward_deny_with_a_warning(caplog):
    """Fails closed: the provider's own fields are unknown, so data_collection deny replaces them (never dropped)."""
    p = {**_provider(), "extra_body": ["provider"]}
    with caplog.at_level(logging.WARNING, logger="app.cloud"):
        m = cloud.to_model(p, {"id": "vendor/a", "extra_body": {"seed": 1}})
    assert m["extra_body"] == {"provider": {"data_collection": "deny"}, "seed": 1}
    assert any("extra_body" in r.getMessage() for r in caplog.records)


def test_provider_without_extra_body_gets_none():
    assert "extra_body" not in cloud.to_model(_provider("scaleway"), {"id": "gpt-oss-120b"})


# --- live list: short cache for errors, no Authorization on a public list, size cap -----------------------------------

def test_failed_fetch_is_cached_briefly_success_for_ttl(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cloud.time, "monotonic", lambda: now[0])
    calls = _fake_get(monkeypatch, [_down(), _ok()])
    p = _provider()
    live, err = cloud.live_models(p)
    assert live is None and err
    now[0] += 29
    assert cloud.live_models(p) == (None, err) and len(calls) == 1   # error still cached
    now[0] += 2
    live, err = cloud.live_models(p)
    assert err is None and set(live) == {"vendor/text-chat"} and len(calls) == 2  # refetched after 30 s
    now[0] += 599
    cloud.live_models(p)
    assert len(calls) == 2                                            # success cached for 600 s
    now[0] += 2
    cloud.live_models(p)
    assert len(calls) == 3


def test_public_list_never_sends_the_key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-SECRET")
    calls = _fake_get(monkeypatch, [_ok()])
    live, err = cloud.live_models(_provider())
    assert err is None and live
    assert calls == [(OR, {})]
    assert all("SECRET" not in json.dumps(h) for _, h in calls)


def test_oversized_list_is_refused(monkeypatch):
    """Refused from its announced length (Content-Length) before any byte is read."""
    monkeypatch.setattr(cloud, "_MAX_LIST_BYTES", 200)
    _fake_get(monkeypatch, [_ok([REC] * 10)])
    live, err = cloud.live_models(_provider())
    assert live is None and "too large" in err


def test_oversized_list_without_length_stops_at_the_cap(monkeypatch):
    """No Content-Length (chunked): the download stops once the cap is passed, the rest is never read."""
    monkeypatch.setattr(cloud, "_MAX_LIST_BYTES", 200)
    read = []

    def chunks():
        for _ in range(1000):
            read.append(1)
            yield b"x" * 100
    _fake_get(monkeypatch, [httpx.Response(200, content=chunks())])
    live, err = cloud.live_models(_provider())
    assert live is None and "too large" in err
    assert len(read) == 3  # 300 bytes > 200: stopped, not 100 kB downloaded


def test_slow_list_is_cut_at_the_deadline(monkeypatch):
    """httpx's timeout is per read: a list that trickles in is cut by the whole-download deadline."""
    monkeypatch.setattr(cloud, "_LIST_DEADLINE", -1)
    _fake_get(monkeypatch, [httpx.Response(200, content=iter([b'{"data": []}']))])
    live, err = cloud.live_models(_provider())
    assert live is None and "TimeoutException" in err


# --- one provider per model id ---------------------------------------------------------------------------------------

def test_add_refuses_an_id_added_under_another_provider(tmp_path, monkeypatch):
    _fake_get(monkeypatch, [_ok()])
    c, _ = _client(tmp_path, seed=[{"provider": "scaleway", "id": "vendor/text-chat"}])
    r = c.post("/api/cloud/add", json={"provider": "openrouter", "id": "vendor/text-chat"})
    assert r.status_code == 409 and "Scaleway" in r.json()["detail"]
    assert json.loads((tmp_path / "cloud-models.json").read_text()) == [
        {"provider": "scaleway", "id": "vendor/text-chat"}]


def test_add_refuses_an_id_in_another_provider_catalog(tmp_path, monkeypatch):
    _fake_get(monkeypatch, [_ok()])
    c, _ = _client(tmp_path)
    r = c.post("/api/cloud/add", json={"provider": "scaleway", "id": "moonshotai/kimi-k2.6"})
    assert r.status_code == 409 and "OpenRouter" in r.json()["detail"]
    assert not (tmp_path / "cloud-models.json").exists()


def test_add_same_provider_twice_stays_ok_and_stored_once(tmp_path, monkeypatch):
    _fake_get(monkeypatch, [_ok()])
    c, _ = _client(tmp_path)
    for _ in range(2):
        assert c.post("/api/cloud/add", json={"provider": "openrouter", "id": "vendor/text-chat"}).json() == {"ok": True}
    stored = json.loads((tmp_path / "cloud-models.json").read_text())
    assert [i["id"] for i in stored] == ["vendor/text-chat"] and stored[0]["label"] == "Text chat"


# --- /api/cloud/remove ------------------------------------------------------------------------------------------------

def test_remove_answers_404_when_nothing_matched(tmp_path):
    c, s = _client(tmp_path, seed=[{"provider": "openrouter", "id": "vendor/text-chat"}])
    r = c.post("/api/cloud/remove", json={"provider": "OpenRouter", "id": "vendor/text-chat"})  # label, not id
    assert r.status_code == 404
    assert [i["id"] for i in cloud.added(s)] == ["vendor/text-chat"]
    assert c.post("/api/cloud/remove", json={"provider": "openrouter", "id": "vendor/text-chat"}).json() == {"ok": True}
    assert cloud.added(s) == []


# --- /api/catalog: provider_id, hidden_cloud uses the same key predicate as load_models --------------------------------

def _catalog(tmp_path, monkeypatch):
    from app.api import catalog as C  # imported here: app.state loads after test_e2e.py's fixture
    cfg, data = tmp_path / "config", tmp_path / "data"
    shutil.copytree(ROOT / "config", cfg)
    (cfg / "models.yaml").write_text("models: []\n", encoding="utf-8")
    data.mkdir()
    (data / "cloud-models.json").write_text(json.dumps([
        {"provider": "openrouter", "id": "vendor/live-x", "label": "Live X", "in_usd": 1.0, "out_usd": 2.0}]),
        encoding="utf-8")
    monkeypatch.setattr(C, "settings", replace(get_settings(), config_dir=cfg, data_dir=data,
                                               prompts_dir=ROOT / "prompts", discover_models=False))
    return C


def test_catalog_cloud_models_carry_provider_id(tmp_path, monkeypatch):
    C = _catalog(tmp_path, monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    m = next(m for m in C.catalog()["models"] if m["id"] == "vendor/live-x")
    assert (m["provider"], m["provider_id"]) == ("OpenRouter", "openrouter")
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert C.catalog()["hidden_cloud"] == [{"provider": "OpenRouter", "provider_id": "openrouter",
                                            "key_env": "OPENROUTER_API_KEY", "count": 1}]


def test_hidden_cloud_uses_the_load_models_predicate(tmp_path, monkeypatch):
    """hidden_cloud counts exactly the models load_models() hides (key variable unset or blank), never one it lists."""
    C = _catalog(tmp_path, monkeypatch)
    for key in ("", "  ", "sk-or-test"):
        monkeypatch.setenv("OPENROUTER_API_KEY", key)
        r = C.catalog()
        listed = "vendor/live-x" in {m["id"] for m in r["models"]}
        assert listed == bool(key.strip())
        assert bool(r["hidden_cloud"]) == (not listed)
