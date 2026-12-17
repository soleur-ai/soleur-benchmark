"""OpenRouter as a second online provider (config/cloud-catalog.yaml): catalog, live list, snapshot, request body,
costs, harness alias and errors. Every network call is faked; a socket guard refuses any host but 127.0.0.1."""
import json
import socket
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import cloud
from app.config import ROOT, get_settings, load_models

OR = "https://openrouter.ai/api/v1/models"
SCW = "https://api.scaleway.ai/v1/models"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    real = socket.create_connection

    def guard(address, *a, **kw):
        if address[0] not in ("127.0.0.1", "localhost"):
            raise AssertionError(f"network call to {address[0]} in a test")
        return real(address, *a, **kw)
    monkeypatch.setattr(socket, "create_connection", guard)
    # tests/test_e2e.py points CONFIG_DIR at its own config for the rest of the session: read the real catalog.
    monkeypatch.setenv("CONFIG_DIR", str(ROOT / "config"))
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)
    monkeypatch.setenv("SCW_BASE_URL", "")
    cloud._live_cache.clear()


def _rec(mid, prompt="0.0000001", completion="0.0000004", **over):
    r = {"id": mid, "name": f"Name {mid}", "context_length": 131072,
         "pricing": {"prompt": prompt, "completion": completion},
         "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
         "top_provider": {"max_completion_tokens": 8192},
         "endpoints": ["/api/v1/chat/completions", "/api/v1/responses"]}
    r.update(over)
    return r


# One record per rejection rule, each failing ONLY that rule (scenario 1 / AC3).
REJECTED = {
    "a": _rec("nvidia/router-x", prompt="-1", completion="-1"),
    "b": _rec("openrouter/fusion", prompt="0.000001"),
    "c": _rec("vendor/m:free"),
    "d": _rec("vendor/m:batch"),
    "e": _rec("vendor/m:online"),
    "f": _rec("vendor/m-noch", endpoints=["/api/v1/completions"]),
    "g": _rec("vendor/img", architecture={"input_modalities": ["text"], "output_modalities": ["image"]}),
    "h": _rec("~vendor/m-latest"),
    "k": _rec("vendor/na", prompt="n/a"),
    "l": _rec("vendor/huge", prompt="1e400"),
}
KEPT = {
    "i": _rec("vendor/text-chat", prompt="0.00000015", completion="0.0000006"),
    "j": _rec("vendor/vision", architecture={"input_modalities": ["text", "image"], "output_modalities": ["text"]}),
}


def _provider():
    return next(p for p in cloud.providers(get_settings()) if p["id"] == "openrouter")


def _settings(tmp_path):
    return replace(get_settings(), data_dir=tmp_path)


def _client(tmp_path, monkeypatch, records=None, down=False, key=None):
    if key:
        monkeypatch.setenv("OPENROUTER_API_KEY", key)
    else:
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("SCW_SECRET_KEY", raising=False)
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append((url, headers))
        if url != OR:
            raise AssertionError(f"request to an unrouted URL: {url}")
        if down:
            raise httpx.ConnectError("down", request=httpx.Request("GET", url))
        data = list(records if records is not None else [*REJECTED.values(), *KEPT.values()])
        return httpx.Response(200, json={"data": data}, request=httpx.Request("GET", url))
    monkeypatch.setattr(cloud.httpx, "get", fake_get)
    s = _settings(tmp_path)
    app = FastAPI()
    app.include_router(cloud.make_router(s, lambda: []))
    return TestClient(app), s, calls


# --- AC1: hidden without the key, shown with it ----------------------------------------------------------------------

def _seed_added(s, entries):
    s.data_dir.mkdir(parents=True, exist_ok=True)
    (s.data_dir / "cloud-models.json").write_text(json.dumps(entries), encoding="utf-8")


def test_hidden_without_key_shown_with_key(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    _seed_added(s, [{"provider": "openrouter", "id": "moonshotai/kimi-k2.6"},
                    {"provider": "openrouter", "id": "vendor/text-chat", "label": "Text", "in_usd": 0.15,
                     "out_usd": 0.6}])
    monkeypatch.setenv("SCW_SECRET_KEY", "scw-secret")
    for blank in (None, "", "  "):
        if blank is None:
            monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
        else:
            monkeypatch.setenv("OPENROUTER_API_KEY", blank)
        assert not [m for m in load_models(s) if m.get("provider") == "OpenRouter"]
    monkeypatch.delenv("SCW_SECRET_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test")
    ors = {m["id"]: m for m in load_models(s) if m.get("provider") == "OpenRouter"}
    assert set(ors) == {"moonshotai/kimi-k2.6", "vendor/text-chat"}
    assert all(m["api"] == "openai" and m["base_url"] == "https://openrouter.ai/api/v1"
               and m["api_key"] == "sk-or-v1-test" for m in ors.values())
    assert (ors["vendor/text-chat"]["price_in_per_mtok"], ors["vendor/text-chat"]["price_out_per_mtok"]) == (0.15, 0.6)
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://proxy.example/api/v1")
    assert next(m for m in load_models(s) if m["id"] == "vendor/text-chat")["base_url"] == "https://proxy.example/api/v1"


# --- AC3: live-list parsing -----------------------------------------------------------------------------------------

def test_live_list_one_record_per_rule():
    got = cloud._parse_live(_provider(), [*REJECTED.values(), *KEPT.values()])
    assert set(got) == {"vendor/text-chat", "vendor/vision"}
    t = got["vendor/text-chat"]
    assert t == {"in_usd": 0.15, "out_usd": 0.6, "images": False, "ctx": 131072, "max_output": 8192,
                 "label": "Name vendor/text-chat"}
    assert got["vendor/vision"]["images"] is True


@pytest.mark.parametrize("rule", sorted(REJECTED))
def test_each_rejected_record_is_rejected_alone(rule):
    """Each rejected record, alone with the kept ones, is the only one dropped: no rule hides behind another."""
    got = cloud._parse_live(_provider(), [REJECTED[rule], *KEPT.values()])
    assert set(got) == {"vendor/text-chat", "vendor/vision"}


def test_scaleway_records_have_empty_meta():
    scw = cloud.providers(get_settings())[0]
    assert cloud._parse_live(scw, [{"id": "gpt-oss-120b", "object": "model"}]) == {"gpt-oss-120b": {}}


def test_malformed_numbers_drop_the_field_not_the_model():
    got = cloud._parse_live(_provider(), [_rec("vendor/x", context_length=True,
                                                top_provider={"max_completion_tokens": "1e400"})])
    assert got["vendor/x"].keys() == {"in_usd", "out_usd", "images", "label"}


def test_public_list_without_key_has_no_authorization(tmp_path, monkeypatch):
    c, _, calls = _client(tmp_path, monkeypatch)
    live, err = cloud.live_models(_provider())
    assert err is None and set(live) == {"vendor/text-chat", "vendor/vision"}
    assert calls == [(OR, {})]
    cloud._live_cache.clear()
    _client(tmp_path, monkeypatch, key="sk-or-v1-abc")
    calls2 = []
    real = cloud.httpx.get
    monkeypatch.setattr(cloud.httpx, "get", lambda u, headers=None, timeout=None: (calls2.append(headers), real(u, headers=headers, timeout=timeout))[1])
    cloud.live_models(_provider())
    assert calls2 == [{"Authorization": "Bearer sk-or-v1-abc"}]


@pytest.mark.parametrize("bad", ["nvidia/router-x", "openrouter/fusion", "vendor/m:free", "vendor/m:batch",
                                 "vendor/m:online", "vendor/m-noch", "vendor/img", "~vendor/m-latest", "vendor/na",
                                 "vendor/huge", "-x/y", "--config=a"])
def test_add_rejects_every_rejected_id(tmp_path, monkeypatch, bad):
    c, _, _ = _client(tmp_path, monkeypatch)
    assert c.post("/api/cloud/add", json={"provider": "openrouter", "id": bad}).status_code == 400


# --- AC4 / AC9f: snapshot at add time ---------------------------------------------------------------------------------

def test_add_stores_the_cached_snapshot(tmp_path, monkeypatch):
    evil = _rec("vendor/evil", name="Evil\u202eName\u200b  \x07 model")
    c, s, _ = _client(tmp_path, monkeypatch, records=[*KEPT.values(), evil])
    body = {"provider": "openrouter", "id": "vendor/text-chat", "label": "POSTED", "in_usd": 99}
    assert c.post("/api/cloud/add", json=body).status_code == 200
    assert c.post("/api/cloud/add", json={"provider": "openrouter", "id": "vendor/evil"}).status_code == 200
    assert c.post("/api/cloud/add", json={"provider": "openrouter", "id": "moonshotai/kimi-k2.6"}).status_code == 200
    stored = json.loads((tmp_path / "cloud-models.json").read_text())
    live, _ = cloud.live_models(_provider())
    assert stored[0] == {"provider": "openrouter", "id": "vendor/text-chat", **live["vendor/text-chat"]}
    assert stored[1]["label"] == "EvilName model"
    assert stored[2] == {"provider": "openrouter", "id": "moonshotai/kimi-k2.6"}  # catalog entry: no snapshot
    assert c.post("/api/cloud/add", json={"id": "vendor/vision"}).status_code == 422
    assert set(cloud.CloudIn.model_fields) == {"provider", "id"}
    assert all(f.is_required() for f in cloud.CloudIn.model_fields.values())
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-SECRETVALUE")
    assert "SECRETVALUE" not in (tmp_path / "cloud-models.json").read_text()
    m = next(m for m in load_models(s) if m["id"] == "vendor/text-chat")
    assert (m["price_in_per_mtok"], m["price_out_per_mtok"], m["price_unknown"]) == (0.15, 0.6, False)


def test_add_answers_503_when_the_list_is_unreachable(tmp_path, monkeypatch):
    c, _, _ = _client(tmp_path, monkeypatch, down=True)
    r = c.post("/api/cloud/add", json={"provider": "openrouter", "id": "vendor/text-chat"})
    assert r.status_code == 503 and "OpenRouter list unreachable" in r.json()["detail"]
    assert c.post("/api/cloud/add", json={"provider": "openrouter", "id": "minimax/minimax-m3"}).status_code == 200


def test_malformed_snapshot_fields_are_dropped_on_load(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    _seed_added(s, [{"provider": "openrouter", "id": "vendor/a", "label": 5, "ctx": "big", "in_usd": -1,
                     "out_usd": True, "images": "yes", "max_output": 0},
                    {"provider": "openrouter", "id": "vendor/old"}])
    assert cloud.added(s) == [{"provider": "openrouter", "id": "vendor/a"}, {"provider": "openrouter", "id": "vendor/old"}]
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    ms = {m["id"]: m for m in load_models(s)}
    assert ms["vendor/old"]["price_unknown"] is True and ms["vendor/a"]["price_unknown"] is True


def test_provider_labels(tmp_path):
    s = _settings(tmp_path)
    _seed_added(s, [{"provider": "openrouter", "id": "vendor/live-only"}, {"provider": "gone", "id": "x/y"}])
    labels = cloud.provider_labels(s)
    assert labels["gpt-oss-120b"] == "Scaleway" and labels["moonshotai/kimi-k2.6"] == "OpenRouter"
    assert labels["vendor/live-only"] == "OpenRouter" and "x/y" not in labels


# --- AC7 (catalog half) and AC10: the model dict ----------------------------------------------------------------------

def test_extra_body_deep_merge_without_shared_mutation():
    p = _provider()
    pinned = cloud.to_model(p, {"id": "vendor/a", "extra_body": {"provider": {"order": ["x"]}}})
    plain = cloud.to_model(p, {"id": "vendor/b"})
    assert pinned["extra_body"] == {"provider": {"data_collection": "deny", "order": ["x"]}}
    assert plain["extra_body"] == {"provider": {"data_collection": "deny"}}
    pinned["extra_body"]["provider"]["order"].append("y")
    assert cloud.to_model(p, {"id": "vendor/b"})["extra_body"] == {"provider": {"data_collection": "deny"}}
    assert plain["strip_body"] == ["models", "route", "plugins", "web_search_options", "preset", "transforms"]
    scw = cloud.to_model(cloud.providers(get_settings())[0], {"id": "gpt-oss-120b"})
    assert "extra_body" not in scw and "strip_body" not in scw


def test_openrouter_entries_deny():
    """CLO condition: every curated OpenRouter entry sends data_collection deny."""
    p = _provider()
    assert p["models"], "no curated OpenRouter entry"
    for e in p["models"]:
        assert cloud.to_model(p, e)["extra_body"]["provider"]["data_collection"] == "deny", e["id"]


def test_max_tokens_capped_by_max_output(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    _seed_added(s, [{"provider": "openrouter", "id": "vendor/small", "max_output": 8192},
                    {"provider": "openrouter", "id": "vendor/large", "max_output": 65536}])
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    ms = {m["id"]: m for m in load_models(s)}
    assert ms["vendor/small"]["max_tokens"] == 8192 and ms["vendor/small"]["max_output"] == 8192
    assert ms["vendor/large"]["max_tokens"] == 16384


def test_insecure_base_url_is_keyless(monkeypatch):
    monkeypatch.setenv("OPENROUTER_BASE_URL", "http://openrouter.example/api/v1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    p = _provider()
    assert cloud._key(p) == "" and cloud.to_model(p, {"id": "vendor/a"})["api_key"] == ""
    monkeypatch.setenv("OPENROUTER_BASE_URL", "http://127.0.0.1:9/api/v1")
    assert cloud._key(_provider()) == "k"
