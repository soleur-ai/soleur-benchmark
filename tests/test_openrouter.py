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
    assert calls2 == [{}]  # public list: never the key, even when it is set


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


def test_extra_body_never_sets_the_model_or_the_usage_report(caplog):
    """A catalog extra_body (provider-level or entry-level) cannot choose the model that answers, add fallback
    models, or turn off the usage report the cost is read from: those keys are dropped, with a warning."""
    p = {**_provider(), "extra_body": {"provider": {"data_collection": "deny"}, "model": "other/cheap"}}
    m = cloud.to_model(p, {"id": "vendor/a", "extra_body": {"models": ["x/y"], "stream_options": {"include_usage":
                                                                                                     False}}})
    assert m["extra_body"] == {"provider": {"data_collection": "deny"}}


def test_proxy_forces_the_model_and_usage_after_extra_body(monkeypatch):
    """Through the proxy too, the tested model and the usage report are set after the extra_body, whatever it holds
    (the extra_body here is built by hand, past cloud._extra_body)."""
    ok = lambda req: httpx.Response(200, text=_sse({"choices": [{"delta": {"content": "x"}, "finish_reason": "stop"}]}))
    up = _or_model(extra_body={"provider": {"data_collection": "deny"}, "model": "other/cheap",
                               "stream_options": {"include_usage": False}})
    router, _, got = _proxy(monkeypatch, ok, up, alias=OR_ALIAS)
    asyncio.run(_read(asyncio.run(_call(router, "POST", "chat/completions",
                                        {"model": OR_ALIAS, "stream": True, "messages": []}))))
    sent = json.loads(got[0].content)
    assert sent["model"] == OR_ID and sent["stream_options"] == {"include_usage": True}


def test_provider_map_ids_come_from_the_provider(tmp_path, monkeypatch):
    """provider_map gives each model its provider's id, not one rebuilt from a label: two providers that share a label
    keep their own ids, and a config/models.yaml entry (label only) gets the one provider with that label."""
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "models.yaml").write_text("models:\n  - {id: yaml-a, provider: Solo}\n  - {id: yaml-b, provider: Twin}\n")
    s = replace(_settings(tmp_path), config_dir=cfg)
    provs = [{"id": "solo", "label": "Solo", "models": [{"id": "a"}]},
             {"id": "twin1", "label": "Twin", "models": [{"id": "t1"}]},
             {"id": "twin2", "label": "Twin", "models": [{"id": "t2"}]}]
    pm = cloud.provider_map(s, provs)
    assert pm["a"] == ("solo", "Solo") and pm["t1"] == ("twin1", "Twin") and pm["t2"] == ("twin2", "Twin")
    assert pm["yaml-a"] == ("solo", "Solo") and pm["yaml-b"] == (None, "Twin")  # ambiguous label: no id


def test_catalog_gives_the_default_scaleway_models_their_provider_id(monkeypatch):
    """/api/catalog: the models of the real config/models.yaml (no provider_id key there) carry the id of their
    provider, as /api/usage and /api/leaderboard report it."""
    from app.api import catalog as K
    from app.config import ROOT
    monkeypatch.setenv("SCW_SECRET_KEY", "test-key")  # cloud models without their key are hidden
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    monkeypatch.setattr(K, "settings", replace(get_settings(), config_dir=ROOT / "config", discover_models=False))
    monkeypatch.setattr(K, "is_installed", lambda m: False)  # Ollama is never asked in a test
    monkeypatch.setattr(K, "size_info", lambda m: {})
    rows = [m for m in K.catalog()["models"] if m["provider"] == "Scaleway"]
    assert rows and all(m["provider_id"] == "scaleway" for m in rows)


def test_pages_compare_the_provider_id_and_read_the_server_split():
    """The JavaScript half: the leaderboard tests the provider id (never its display label) and the Usage tab shows
    the server's total.by_provider (never recomputes it)."""
    from app.config import ROOT
    js = ROOT / "app" / "static" / "js" / "pages"
    lb, us = (js / "leaderboard.js").read_text(), (js / "usage.js").read_text()
    assert 'e.provider_id === "openrouter"' in lb and '"OpenRouter"' not in lb.replace('T("OpenRouter', "")
    assert "t.by_provider" in us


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


# --- Proxy, in-process (AC6, AC7 proxy half, AC9, AC9d table, AC9e proxy, AC9g paths, AC10 proxy half, 8b) ---------------
import asyncio  # noqa: E402

from starlette.requests import Request as _Request  # noqa: E402

_REAL_CLIENT = httpx.AsyncClient
OR_ID, OR_ALIAS = "openai/gpt-oss-120b", "openai_gpt-oss-120b"
MARK = "BALANCE-MARKER-123"


def _or_model(**over):
    m = cloud.to_model(_provider(), {"id": OR_ID, "in_usd": 1.0, "out_usd": 2.0})
    m.update({"base_url": "http://up.test/v1", "api_key": "sk-or-v1-" + "a" * 40, **over})
    return m


def _sse(*frames) -> str:
    return "".join(f"data: {json.dumps(f)}\n\n" for f in frames) + "data: [DONE]\n\n"


def _proxy(monkeypatch, handler, upstream, alias=None):
    """Proxy router over a MockTransport upstream. Returns (router, collector, requests received upstream)."""
    from app import proxy
    from app.runner import UsageCollector
    got = []

    def recorder(req):
        got.append(req)
        return handler(req)
    monkeypatch.setattr(proxy.httpx, "AsyncClient",
                        lambda **kw: _REAL_CLIENT(transport=httpx.MockTransport(recorder), **kw))
    col = UsageCollector()
    col.start("k", upstream, alias=alias)
    return proxy.make_router(col, 10), col, got


def _call(router, method, path, body=None):
    """Calls the relay endpoint directly (no HTTP client): a streamed answer can be read frame by frame. `body`:
    sent as JSON, or as is when it is bytes."""
    raw = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b""

    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}
    req = _Request({"type": "http", "method": method, "path": "/", "headers": [], "query_string": b""}, receive)
    return router.routes[0].endpoint(run_key="k", path=path, request=req)


async def _read(resp, on_frame=None) -> list[str]:
    out = []
    async for chunk in resp.body_iterator:
        line = chunk if isinstance(chunk, str) else chunk.decode()
        out.append(line)
        if on_frame:
            on_frame(line)
    return out


def _body(resp) -> dict:
    return json.loads(resp.body)


def test_proxy_strips_then_merges_extra_body_and_forces_the_real_id(monkeypatch):
    """AC6/AC7: our provider object REPLACES the harness's; fallback models / plugins never reach OpenRouter; a
    Scaleway-shaped upstream gets no provider key."""
    ok = lambda req: httpx.Response(200, text=_sse({"choices": [{"delta": {"content": "x"}, "finish_reason": "stop"}]}))
    harness_body = {"model": OR_ALIAS, "stream": True, "messages": [{"role": "user", "content": "hi"}],
                    "provider": {"data_collection": "allow", "order": ["X"]}, "models": ["a/b"],
                    "plugins": [{"id": "web"}], "route": "fallback", "preset": "p", "transforms": ["t"],
                    "web_search_options": {}}
    router, _, got = _proxy(monkeypatch, ok, _or_model(), alias=OR_ALIAS)
    asyncio.run(_read(asyncio.run(_call(router, "POST", "chat/completions", dict(harness_body)))))
    sent = json.loads(got[0].content)
    assert sent["model"] == OR_ID and sent["provider"] == {"data_collection": "deny"}
    assert not {"models", "plugins", "route", "preset", "transforms", "web_search_options"} & set(sent)
    scw = {"id": "gpt-oss-120b", "provider": "Scaleway", "requires_env": "SCW_SECRET_KEY", "base_url": "http://up.test/v1",
           "api_key": "k", "max_tokens": 16384}
    router, _, got = _proxy(monkeypatch, ok, scw)
    asyncio.run(_read(asyncio.run(_call(router, "POST", "chat/completions",
                                        {"stream": True, "messages": [{"role": "user", "content": "hi"}]}))))
    assert "provider" not in json.loads(got[0].content)


def test_proxy_cost_per_call_with_price_fallback(monkeypatch):
    """AC6 / scenario 8b: the first call reports usage.cost only in its final chunk, the second tokens only."""
    frames = iter([
        _sse({"choices": [{"delta": {"content": "a"}, "finish_reason": "stop"}]},
             {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 50, "cost": 0.01}}),
        _sse({"choices": [{"delta": {"content": "b"}, "finish_reason": "stop"}]},
             {"choices": [], "usage": {"prompt_tokens": 200, "completion_tokens": 20}})])
    router, col, _ = _proxy(monkeypatch, lambda req: httpx.Response(200, text=next(frames)), _or_model())
    for _ in range(2):
        asyncio.run(_read(asyncio.run(_call(router, "POST", "chat/completions",
                                            {"stream": True, "messages": [{"role": "user", "content": "x"}]}))))
    st = col.get("k")
    assert st["cost"] == pytest.approx(0.01 + (200 * 1.0 + 20 * 2.0) / 1e6)
    assert (st["in"], st["out"], st["outcomes"]) == (300, 70, {1: ("ok", None), 2: ("ok", None)})


def test_proxy_caps_a_harness_request_at_max_output(monkeypatch):
    """AC10 (proxy half): a harness asking for 32,000 tokens is capped at the model's max_output."""
    router, _, got = _proxy(monkeypatch, lambda req: httpx.Response(200, json={"choices": []}),
                            _or_model(max_output=8192, max_tokens=8192))
    asyncio.run(_call(router, "POST", "chat/completions", {"max_tokens": 32000, "messages": []}))
    assert json.loads(got[0].content)["max_tokens"] == 8192


def test_proxy_lists_the_alias(monkeypatch):
    """AC9: GET models lists the alias the harness was given; GET models/<alias> is answered by the proxy with that
    same entry (the upstream does not know the alias); GET models/<any other id> is relayed."""
    router, col, got = _proxy(monkeypatch, lambda req: httpx.Response(200, json={"data": [{"id": OR_ID}]}),
                              _or_model(), alias=OR_ALIAS)
    listed = _body(asyncio.run(_call(router, "GET", "models")))["data"]
    assert [m["id"] for m in listed] == [OR_ID, OR_ALIAS]
    r = asyncio.run(_call(router, "GET", f"models/{OR_ALIAS}"))
    assert r.status_code == 200 and _body(r) == listed[1]
    assert asyncio.run(_call(router, "GET", f"models/{OR_ID}")).status_code == 200
    assert [str(r.url) for r in got] == ["http://up.test/v1/models", f"http://up.test/v1/models/{OR_ID}"]
    assert col.get("k")["outcomes"] == {} and col.get("k")["calls"] == 0  # GET models: not a model call


@pytest.mark.parametrize("path", ["chat/completions", "responses"])
@pytest.mark.parametrize("raw", [b"[1, 2]", b'"hi"', b"3", b"null", b"{not json", b"\xff\xfe", b""])
def test_proxy_refuses_a_body_that_is_not_a_json_object(monkeypatch, path, raw):
    """Security F6: a model call whose body is not a JSON object (array, scalar, invalid JSON, nothing) gets 400; it
    never reaches the provider with the paid key, and is not counted as a model call."""
    router, col, got = _proxy(monkeypatch, lambda req: httpx.Response(200, json={}), _or_model())
    r = asyncio.run(_call(router, "POST", path, raw))
    assert r.status_code == 400 and _body(r)["error"]["code"] == 400 and got == []
    assert col.get("k")["calls"] == 0 and col.get("k")["outcomes"] == {}


@pytest.mark.parametrize("method,path", [("POST", "completions"), ("GET", "key"), ("GET", "credits"),
                                         ("GET", "chat/completions"), ("POST", "models"),
                                         ("GET", "models/../key"), ("GET", "models/%2e%2e/key")])
def test_proxy_relays_only_model_calls(monkeypatch, method, path):
    """AC9g: any other path or method gets 404 and the upstream receives nothing."""
    router, _, got = _proxy(monkeypatch, lambda req: httpx.Response(200, json={}), _or_model())
    r = asyncio.run(_call(router, method, path, {"prompt": "x"} if method == "POST" else None))
    assert r.status_code == 404 and _body(r)["error"]["message"] == "path not relayed by the benchmark proxy"
    assert got == []


def test_proxy_never_follows_a_redirect(monkeypatch):
    router, _, got = _proxy(monkeypatch, lambda req: httpx.Response(
        302, headers={"Location": "http://elsewhere.test/v1/key"}, text="moved"), _or_model())
    r = asyncio.run(_call(router, "POST", "chat/completions", {"messages": []}))
    assert r.status_code == 302 and len(got) == 1 and "location" not in r.headers
    r = asyncio.run(_call(router, "POST", "chat/completions", {"stream": True, "messages": []}))
    assert r.status_code == 302 and len(got) == 2


FIXED_402 = "no OpenRouter credits left (HTTP 402): top up your account, then re-run the failed runs"
FIXED_401 = "OpenRouter refused the API key (HTTP 401): check OPENROUTER_API_KEY in .env, then restart the app"


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("status,fixed", [(401, FIXED_401), (402, FIXED_402)])
def test_proxy_account_errors_get_a_fixed_body(monkeypatch, stream, status, fixed):
    """AC9d (i) / AC9e: the upstream 401/402 body (balance) never reaches the harness; the call is recorded failed."""
    up = {"error": {"code": status, "message": f"{MARK} you can afford 1234 tokens", "metadata": {"x": MARK}}}
    router, col, _ = _proxy(monkeypatch, lambda req: httpx.Response(status, json=up), _or_model())
    r = asyncio.run(_call(router, "POST", "chat/completions", {"stream": stream, "messages": []}))
    assert r.status_code == status and _body(r) == {"error": {"code": status, "message": fixed}}
    assert col.get("k")["outcomes"] == {1: ("failed", fixed)} and col.get("k")["last_error"] == fixed


@pytest.mark.parametrize("stream", [False, True])
def test_proxy_other_errors_keep_code_and_message_only(monkeypatch, stream):
    """AC9e: a 403 moderation body loses its metadata (flagged prompt excerpt, raw upstream error); a 500 is passed
    on but not recorded as a failed call (a run whose deliverable was written is kept, as today)."""
    meta = {"error": {"code": 403, "message": "Input\x07 flagged",
                      "metadata": {"flagged_input": "FLAG-MARKER", "raw": "RAW-MARKER"}}, "user_id": "u"}
    router, col, _ = _proxy(monkeypatch, lambda req: httpx.Response(403, json=meta), _or_model())
    r = asyncio.run(_call(router, "POST", "chat/completions", {"stream": stream, "messages": []}))
    assert _body(r) == {"error": {"code": 403, "message": "Input flagged"}}
    assert col.get("k")["outcomes"] == {}
    router, col, _ = _proxy(monkeypatch, lambda req: httpx.Response(502, text="<h1>Bad gateway</h1>"), _or_model())
    r = asyncio.run(_call(router, "POST", "chat/completions", {"stream": stream, "messages": []}))
    assert r.status_code == 502 and _body(r) == {"error": {"code": 502, "message": "<h1>Bad gateway</h1>"}}


CHAT_OK = {"choices": [{"delta": {}, "finish_reason": "stop"}]}


@pytest.mark.parametrize("path,frame,outcome", [
    ("chat/completions", {"error": {"code": 502, "message": "gone"}}, "failed"),                      # error only
    ("chat/completions", {"choices": [{"delta": {}, "finish_reason": "error"}]}, "failed"),          # finish only
    ("responses", {"type": "response.in_progress", "response": {"status": "failed"}}, "failed"),     # status
    ("responses", {"type": "error", "code": "server_error", "message": "gone"}, "failed"),           # type error
    ("responses", {"type": "response.failed", "response": {"error": {"message": "gone"}}}, "failed"),
    ("chat/completions", CHAT_OK, "ok"),
    ("responses", {"type": "response.completed", "response": {"usage": {"input_tokens": 1}}}, "ok"),
    ("responses", {"type": "response.incomplete", "response": {"usage": {"input_tokens": 1}}}, "ok"),
])
def test_outcome_shapes_recorded_before_the_frame_is_passed_on(monkeypatch, path, frame, outcome):
    """AC9d table + (iv): the outcome of a call is in the collector when its terminal frame reaches the harness."""
    router, col, _ = _proxy(monkeypatch, lambda req: httpx.Response(200, text=_sse({"choices": [{"delta": {
        "content": "a"}}]}, frame)), _or_model())
    seen_at_frame = []

    def on_frame(line):
        if line.startswith("data:") and "[DONE]" not in line and '"content": "a"' not in line:
            seen_at_frame.append(dict(col.get("k")["outcomes"]))
    asyncio.run(_read(asyncio.run(_call(router, "POST", path, {"stream": True, "input": []})), on_frame))
    assert seen_at_frame and seen_at_frame[0][1][0] == outcome


def test_get_models_records_nothing(monkeypatch):
    router, col, _ = _proxy(monkeypatch, lambda req: httpx.Response(200, json={"data": []}), _or_model())
    asyncio.run(_call(router, "GET", "models"))
    assert col.get("k")["outcomes"] == {} and col.get("k")["calls_seq"] == 0


def test_mid_stream_error_chunks_are_rebuilt(monkeypatch):
    """AC9d (iv-b): a 402 error chunk carries the fixed text; any error chunk keeps code + message only."""
    frames = iter([
        _sse({"error": {"code": 402, "message": f"{MARK} left"}, "choices": [{"finish_reason": "error"}]}),
        _sse({"error": {"code": 502, "message": "gone\x07", "metadata": {"raw": "RAW-MARKER"}}, "id": "x"})])
    router, col, _ = _proxy(monkeypatch, lambda req: httpx.Response(200, text=next(frames)), _or_model())
    out = asyncio.run(_read(asyncio.run(_call(router, "POST", "chat/completions", {"stream": True}))))
    assert MARK not in "".join(out) and json.loads(out[0][5:]) == {
        "error": {"code": 402, "message": FIXED_402}, "choices": [{"index": 0, "delta": {}, "finish_reason": "error"}]}
    out = asyncio.run(_read(asyncio.run(_call(router, "POST", "chat/completions", {"stream": True}))))
    assert json.loads(out[0][5:])["error"] == {"code": 502, "message": "gone"} and "RAW-MARKER" not in "".join(out)
    assert col.get("k")["outcomes"] == {1: ("failed", FIXED_402), 2: ("failed", "gone")}


# --- Realistic OpenRouter streams, direct path (run_direct) and proxy (test-design P3-3) ----------------------------------
# OpenRouter sends `: OPENROUTER PROCESSING` SSE comments while it waits, its frames arrive in pieces of any size, the
# usage (with `cost`) comes in the last data frame, and a mid-stream error may be the very last frame (no [DONE]),
# carrying the usage billed so far or nothing at all.
KEEPALIVE = ": OPENROUTER PROCESSING"
OK_USAGE = {"prompt_tokens": 120, "completion_tokens": 4, "cost": 0.0042}
OK_FRAMES = ([{"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]}]
             + [{"choices": [{"index": 0, "delta": {"content": w}}]} for w in ("Hel", "lo ", "wor", "ld")]
             + [{"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}, {"choices": [], "usage": OK_USAGE}])
ERR_USAGE = {"prompt_tokens": 120, "completion_tokens": 2, "cost": 0.0031}
_ERR = {"error": {"code": 502, "message": "provider died"},
        "choices": [{"index": 0, "delta": {"content": ""}, "finish_reason": "error"}]}
ERR_LAST = {"usage": [{**_ERR, "usage": ERR_USAGE}], "no-usage": [_ERR]}
HEAD_FRAMES = [{"choices": [{"index": 0, "delta": {"content": w}}]} for w in ("Hel", "lo")]


class _Pieces(httpx.AsyncByteStream):
    """A response body read in `size`-byte pieces: a frame, even its JSON or its UTF-8, is split across reads."""

    def __init__(self, data: bytes, size: int):
        self.data, self.size = data, size

    async def __aiter__(self):
        for i in range(0, len(self.data), self.size):
            yield self.data[i:i + self.size]


def _or_sse(frames, keepalive=True, done=True) -> str:
    """Frames as OpenRouter sends them: UTF-8 JSON (not \\u escapes), so a multi-byte character can be split."""
    text = "".join((KEEPALIVE + "\n\n" if keepalive else "") + f"data: {json.dumps(f, ensure_ascii=False)}\n\n"
                   for f in frames)
    return text + ("data: [DONE]\n\n" if done else "")


def _or_stream(frames, keepalive=True, size=7, done=True) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "text/event-stream"},
                          stream=_Pieces(_or_sse(frames, keepalive, done).encode(), size))


def _direct(monkeypatch, make):
    from types import SimpleNamespace

    from app import runner
    monkeypatch.setattr(runner.httpx, "AsyncClient",
                        lambda **kw: _REAL_CLIENT(transport=httpx.MockTransport(lambda req: make()), **kw))
    return asyncio.run(runner.run_direct(_or_model(), "ctx", "prompt", SimpleNamespace(temperature=0, request_timeout=10)))


SPLITS = pytest.mark.parametrize("size,keepalive", [(5, False), (1 << 16, True), (3, True)])


@SPLITS
def test_direct_split_stream_with_keepalive(monkeypatch, size, keepalive):
    """(a) many small pieces, usage + cost in the last data frame; (b) keep-alive comments are ignored."""
    r = _direct(monkeypatch, lambda: _or_stream(OK_FRAMES, keepalive, size))
    assert (r.response, r.tokens_in, r.tokens_out, r.tokens_estimated) == ("Hello world", 120, 4, False)
    assert r.extra == {"finish_reason": "stop", "cost_usd": 0.0042}


@pytest.mark.parametrize("size", [1, 2, 3, 5])
def test_direct_stream_with_utf8_split_across_reads(monkeypatch, size):
    """A multi-byte character (é: 2 bytes, 日本: 3 bytes each) cut between two reads is rebuilt, not replaced."""
    frames = [{"choices": [{"delta": {"content": "Café "}}]}, {"choices": [{"delta": {"content": "日本"}}]},
              {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 9, "completion_tokens": 2,
                                                                         "cost": 0.001}}]
    r = _direct(monkeypatch, lambda: _or_stream(frames, True, size))
    assert r.response == "Café 日本" and r.extra["cost_usd"] == pytest.approx(0.001)


@SPLITS
def test_proxy_split_stream_with_keepalive(monkeypatch, size, keepalive):
    """(a) + (b) through the proxy: every frame is passed on whole, the keep-alive comment too (SSE clients ignore
    it); the measured cost and the outcome are recorded."""
    router, col, _ = _proxy(monkeypatch, lambda req: _or_stream(OK_FRAMES, keepalive, size), _or_model())
    out = asyncio.run(_read(asyncio.run(_call(router, "POST", "chat/completions", {"stream": True, "messages": []}))))
    assert [json.loads(x[5:]) for x in out if x.startswith("data:") and "[DONE]" not in x] == OK_FRAMES
    assert out.count(KEEPALIVE + "\n") == (len(OK_FRAMES) if keepalive else 0)
    st = col.get("k")
    assert (st["cost"], st["in"], st["out"], st["chunks"]) == (pytest.approx(0.0042), 120, 4, 4)
    assert st["outcomes"] == {1: ("ok", None)} and st["last_error"] is None


@pytest.mark.parametrize("case", sorted(ERR_LAST))
def test_direct_error_frame_last(monkeypatch, case):
    """(c) the error frame ends the stream: the call fails, the text before it is dropped, the billed cost is kept
    when the frame carries usage."""
    with pytest.raises(RuntimeError) as err:
        _direct(monkeypatch, lambda: _or_stream(HEAD_FRAMES + ERR_LAST[case], done=False))
    assert str(err.value) == "upstream error: provider died"
    if case == "usage":
        assert err.value.usage == {"in": 120, "out": 2, "finish_reason": None, "cost": 0.0031}
    else:
        assert err.value.usage is None


@pytest.mark.parametrize("case", sorted(ERR_LAST))
def test_proxy_error_frame_last(monkeypatch, case):
    """(c) through the proxy: the call is recorded failed before the rebuilt frame (code + message, no usage) is
    passed on; the billed cost is counted when the frame carries usage."""
    router, col, _ = _proxy(monkeypatch, lambda req: _or_stream(HEAD_FRAMES + ERR_LAST[case], done=False), _or_model())
    out = asyncio.run(_read(asyncio.run(_call(router, "POST", "chat/completions", {"stream": True, "messages": []}))))
    data = [json.loads(x[5:]) for x in out if x.startswith("data:")]
    assert data[:-1] == HEAD_FRAMES and data[-1] == {
        "error": {"code": 502, "message": "provider died"}, "choices": [{"index": 0, "delta": {}, "finish_reason": "error"}]}
    st = col.get("k")
    assert st["outcomes"] == {1: ("failed", "provider died")}
    billed = (pytest.approx(0.0031), 120, 2, True) if case == "usage" else (0.0, 0, 0, False)
    assert (st["cost"], st["in"], st["out"], st["seen_usage"]) == billed


# --- Harness alias (AC9b) ---------------------------------------------------------------------------------------------

def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, list):
        for x in obj:
            yield from _strings(x)
    elif isinstance(obj, dict):
        for x in obj.values():
            yield from _strings(x)


def test_every_harness_renders_the_alias(tmp_path):
    """AC9b: through the mapping run_cli uses, every {model} of every harness (command, files, env, judge variant)
    becomes the alias, never the raw vendor/model id; Ollama hf.co ids and Scaleway ids render unchanged."""
    from app import runner
    from app.config import _load_yaml
    from app.judge import judge_variant
    harnesses = [h for h in _load_yaml(ROOT / "config" / "harnesses.yaml")["harnesses"] if h.get("type") == "cli"]
    assert harnesses
    mapping = runner.harness_mapping(_or_model(), "http://127.0.0.1:1/proxy/r/v1", tmp_path, "the prompt")
    assert mapping["model"] == OR_ALIAS
    total = 0
    for h in harnesses:
        for variant in (h, judge_variant(h)):
            parts = {k: variant.get(k) for k in ("command", "files", "env")}
            n = sum(s.count("{model}") for s in _strings(parts))
            rendered = list(_strings({k: runner._render(v, mapping) if not isinstance(v, dict)
                                      else {f: runner._render(str(t), mapping) for f, t in v.items()}
                                      for k, v in parts.items() if v}))
            assert sum(s.count(OR_ALIAS) for s in rendered) == n, h["id"]
            assert not any(OR_ID in s for s in rendered), h["id"]
            total += n
    assert total >= 1
    for model in ({"id": "hf.co/user/Model-GGUF:Q4_K_M", "api": "ollama"}, {"id": "glm-5.3", "api": "openai"}):
        assert runner.harness_mapping(model, "u", tmp_path, "p")["model"] == model["id"]


@pytest.mark.parametrize("bad", ["-rf/x", "a" * 101, "_x"])
def test_unsafe_alias_is_refused(bad):
    from app import runner
    with pytest.raises(runner.Unavailable):
        runner.harness_model_id({"id": bad, "api": "openai"})


# --- Secrets (AC9g, item 11 and 13) -----------------------------------------------------------------------------------
OR_KEY = "sk-or-v1-" + "0123456789abcdef" * 4  # 64 hex digits, as OpenRouter keys
SCW_KEY = "scw-TESTMARKER-0000"


def test_child_env_has_no_key(monkeypatch):
    from app import runner
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    monkeypatch.setenv("SCW_SECRET_KEY", SCW_KEY)
    monkeypatch.setenv("UPSTREAM_API_KEY", "upstream-secret-1")
    monkeypatch.setenv("SOME_COPY", OR_KEY)
    monkeypatch.setenv("BENCH_HARMLESS", "1")
    env = runner.child_env(get_settings())
    assert not {"OPENROUTER_API_KEY", "SCW_SECRET_KEY", "UPSTREAM_API_KEY", "SOME_COPY"} & set(env)
    assert OR_KEY not in json.dumps(env) and SCW_KEY not in json.dumps(env) and env["BENCH_HARMLESS"] == "1"


def test_scrub_secrets(monkeypatch):
    from app.share import scrub_payload_secrets, scrub_secrets
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    monkeypatch.setenv("SCW_SECRET_KEY", SCW_KEY)
    other = "sk-or-v1-" + "f" * 30  # not this PC's key, still an OpenRouter key
    assert scrub_secrets(f"key={OR_KEY} scw={SCW_KEY} other={other}") == \
        "key=[redacted key] scw=[redacted key] other=[redacted key]"
    assert scrub_secrets(None) is None and scrub_secrets("") == ""
    assert scrub_payload_secrets({"runs": [{"response": f'"{SCW_KEY}"'}]}) == {"runs": [{"response": '"[redacted key]"'}]}
    monkeypatch.setenv("SCW_SECRET_KEY", "short")  # under 8 characters: never replaced (would hit ordinary words)
    assert scrub_secrets("a short text") == "a short text"


# --- Harness runs through the real proxy (AC6, AC9d ii-vii, AC9g) -------------------------------------------------------
import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

import uvicorn  # noqa: E402
from fastapi import Request as _Req  # noqa: E402
from fastapi.responses import JSONResponse, StreamingResponse  # noqa: E402

RECEIVED: list[dict] = []
_COL: dict = {}
_upstream = FastAPI()


def _case(body: dict) -> str:
    msgs = body.get("messages") or body.get("input") or [{}]
    return str(msgs[-1].get("content", "")) if isinstance(msgs[-1], dict) else ""


@_upstream.post("/up/v1/chat/completions")
async def _up_chat(req: _Req):
    body = await req.json()
    RECEIVED.append(body)
    case = _case(body)
    usage = {"prompt_tokens": 100, "completion_tokens": 50}
    if case.startswith("cost="):
        usage["cost"] = float(case[5:])
    for status in (401, 402):
        if case == f"err{status}":
            return JSONResponse({"error": {"code": status, "message": f"{MARK} can afford 1234 tokens"}}, status)
    if case == "http500":
        return JSONResponse({"error": {"code": 500, "message": f"{MARK} upstream down"}}, 500)
    if case in ("split", "err-last-usage", "err-last-no-usage"):  # realistic shapes (see _or_sse), in 3-byte pieces
        frames, done = (OK_FRAMES, True) if case == "split" else (HEAD_FRAMES + ERR_LAST[case[9:]], False)
        text = _or_sse(frames, done=done).encode()
        return StreamingResponse(iter([text[i:i + 3] for i in range(0, len(text), 3)]), media_type="text/event-stream")
    frames = [{"choices": [{"delta": {"content": "Hello"}}]}]
    if case == "err-chunk":
        frames.append({"error": {"code": 502, "message": "provider died"}, "choices": [{"finish_reason": "error"}]})
    elif case == "err-chunk-402":
        frames.append({"error": {"code": 402, "message": f"{MARK} left"}, "choices": [{"finish_reason": "error"}]})
    else:
        frames.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
    frames.append({"choices": [], "usage": usage})
    return StreamingResponse(iter([_sse(*frames)]), media_type="text/event-stream")


@_upstream.post("/up/v1/responses")
async def _up_responses(req: _Req):
    RECEIVED.append(await req.json())
    events = [{"type": "response.created", "response": {"status": "in_progress"}},
              {"type": "response.failed", "response": {"status": "failed", "error": {
                  "code": "server_error", "message": "responses broke"}, "usage": {"input_tokens": 9, "output_tokens": 1}}}]
    return StreamingResponse(iter([_sse(*events)]), media_type="text/event-stream")


@_upstream.get("/up/v1/models")
async def _up_models():
    return {"data": [{"id": OR_ID, "object": "model"}]}


@_upstream.get("/up/v1/models/{mid:path}")
async def _up_model(mid: str):
    return JSONResponse({"error": {"code": 404, "message": "no such model"}}, 404)


@pytest.fixture(scope="module")
def harness_server():
    from app.proxy import make_router
    from app.runner import UsageCollector
    col = UsageCollector()
    _upstream.include_router(make_router(col, 10))
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(_upstream, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    yield port, col
    server.should_exit = True


def _chat(case, **extra):
    return {"path": "chat/completions", "body": {"stream": True, "messages": [{"role": "user", "content": case}], **extra}}


def _run_harness(harness_server, monkeypatch, steps, exit_code=None, printed=None):
    """runner.run_cli with fake_agent.py against the fake upstream, model = an OpenRouter-shaped id."""
    from app import runner
    port, col = harness_server
    RECEIVED.clear()
    env = {"FAKE_AGENT_STEPS": json.dumps(steps), "FAKE_AGENT_MODEL": "{model}"}
    if exit_code:
        env["FAKE_AGENT_EXIT"] = str(exit_code)
    if printed:
        env["FAKE_AGENT_PRINT"] = printed
    harness = {"id": "fake", "type": "cli", "env": env,
               "command": [sys.executable, str(ROOT / "tests" / "fake_agent.py"), "{prompt}", "--model={model}"],
               "files": {".home/cfg.json": '{"model": "bench/{model}", "url": "{base_url}"}'}}
    model = _or_model(base_url=f"http://127.0.0.1:{port}/up/v1")
    s = replace(get_settings(), proxy_public_url=f"http://127.0.0.1:{port}", harness_timeout=30, request_timeout=10,
                keep_workdirs=False)
    return asyncio.run(runner.run_cli(harness, model, "ctx", "do it", s, f"r{time.time_ns()}", col))


def test_harness_costs_alias_and_upstream_bodies(harness_server, monkeypatch):
    """AC6: cost = measured cost of the first call + tokens x price of the second; the upstream sees the real id and
    data_collection deny, the harness only the alias; its own routing fields never reach the upstream."""
    r = _run_harness(harness_server, monkeypatch, [
        _chat("cost=0.01"),
        _chat("nocost", provider={"data_collection": "allow", "order": ["X"]}, models=["a/b"], plugins=[{"id": "web"}])])
    assert r.extra["cost_usd"] == pytest.approx(0.01 + (100 * 1.0 + 50 * 2.0) / 1e6)
    assert all(b["model"] == OR_ID and b["provider"] == {"data_collection": "deny"} for b in RECEIVED)
    assert not {"models", "plugins"} & set(RECEIVED[1])
    seen = r.extra["files"]["seen-config.txt"]
    assert seen.count(OR_ALIAS) == 2 and OR_ID not in seen  # argument --model=<alias> + .home/cfg.json
    assert json.loads(r.extra["files"]["env-dump.txt"])["FAKE_AGENT_MODEL"] == OR_ALIAS


def test_harness_env_has_no_key_and_printed_key_is_scrubbed(harness_server, monkeypatch):
    """AC9g: the agent's environment holds no key; a key it prints is redacted before storing and sharing."""
    from app.share import scrub_secrets
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    monkeypatch.setenv("SCW_SECRET_KEY", SCW_KEY)
    monkeypatch.setenv("COPY_OF_THE_KEY", OR_KEY)
    r = _run_harness(harness_server, monkeypatch, [_chat("ok")])
    dump = r.extra["files"]["env-dump.txt"]
    assert "TESTMARKER" not in dump and OR_KEY not in dump
    assert not {"OPENROUTER_API_KEY", "SCW_SECRET_KEY", "COPY_OF_THE_KEY"} & set(json.loads(dump))
    r = _run_harness(harness_server, monkeypatch, [_chat("ok")], printed=OR_KEY)  # as if it had read .env
    assert OR_KEY in r.response and OR_KEY not in scrub_secrets(r.response)


def _fails(harness_server, monkeypatch, steps, **kw) -> str:
    with pytest.raises(RuntimeError) as err:
        _run_harness(harness_server, monkeypatch, steps, **kw)
    return str(err.value)


def test_harness_402_never_leaks_the_balance(harness_server, monkeypatch):
    """AC9d (i): the run fails with the fixed text, the upstream balance text is nowhere; (vii) positive control:
    the same run with an HTTP 500 carrying the marker shows it (the agent does print what it receives)."""
    msg = _fails(harness_server, monkeypatch, [_chat("ok"), _chat("err402")], exit_code=1)
    assert FIXED_402 in msg and MARK not in msg
    msg = _fails(harness_server, monkeypatch, [_chat("ok"), _chat("err402")])
    assert msg == f"the model's last call failed upstream: {FIXED_402}"
    msg = _fails(harness_server, monkeypatch, [_chat("ok"), _chat("http500")], exit_code=1)
    assert MARK in msg


def test_harness_error_chunk_then_models_is_an_error(harness_server, monkeypatch):
    """AC9d (ii): the last model call failed; a later GET models does not hide it."""
    msg = _fails(harness_server, monkeypatch, [_chat("err-chunk"), {"method": "GET", "path": "models"}])
    assert msg == "the model's last call failed upstream: provider died"


def test_harness_trailing_404_on_models_is_a_success(harness_server, monkeypatch):
    """AC9d (iii). (GET models/<alias> is answered by the proxy itself: the 404 comes from another id.)"""
    r = _run_harness(harness_server, monkeypatch, [_chat("ok"), {"method": "GET", "path": f"models/{OR_ID}"}])
    assert r.response and r.extra["llm_calls"] == 1


def test_harness_split_stream_with_keepalive(harness_server, monkeypatch):
    """P3-3 (a) + (b) end to end: 3-byte pieces and keep-alive comments; the measured cost is the run's cost."""
    r = _run_harness(harness_server, monkeypatch, [_chat("split")])
    assert (r.tokens_in, r.tokens_out, r.extra["cost_usd"]) == (120, 4, pytest.approx(0.0042))


@pytest.mark.parametrize("case", sorted(ERR_LAST))
def test_harness_error_frame_last(harness_server, monkeypatch, case):
    """P3-3 (c) end to end: the run fails on the error frame that ends the stream; its billed cost is kept when the
    frame carries usage, and is unknown (None, not $0) when nothing was reported."""
    with pytest.raises(RuntimeError) as err:
        _run_harness(harness_server, monkeypatch, [_chat(f"err-last-{case}")])
    assert str(err.value) == "the model's last call failed upstream: provider died"
    billed = {"in": 120, "out": 2, "cost": pytest.approx(0.0031)} if case == "usage" else {"in": 0, "out": 0, "cost": None}
    assert {k: err.value.usage[k] for k in billed} == billed


def test_harness_early_failure_then_success(harness_server, monkeypatch):
    """AC9d (iv): only the LAST model call decides."""
    r = _run_harness(harness_server, monkeypatch, [_chat("err-chunk"), _chat("ok")])
    assert r.extra["llm_calls"] == 2


def test_harness_402_chunk_fixed_text(harness_server, monkeypatch):
    """AC9d (iv-b): the harness receives (and prints) the fixed text, never the marker."""
    msg = _fails(harness_server, monkeypatch, [_chat("err-chunk-402")], exit_code=1)
    assert FIXED_402 in msg and MARK not in msg and msg.endswith(f"; last upstream error: {FIXED_402}")


def test_harness_http500_with_deliverable_is_a_success(harness_server, monkeypatch):
    """AC9d (v): another HTTP error is not a failed call: a run whose deliverable was written is kept, as today."""
    r = _run_harness(harness_server, monkeypatch, [_chat("ok"), _chat("http500")])
    assert "index.html" in r.extra["files"]


def test_harness_responses_failed(harness_server, monkeypatch):
    """AC9d (vi): a Responses stream ending in response.failed is an error; its tokens are kept with it."""
    with pytest.raises(RuntimeError) as err:
        _run_harness(harness_server, monkeypatch, [{"path": "responses", "body": {"stream": True, "input": []}}])
    assert str(err.value) == "the model's last call failed upstream: responses broke"
    assert err.value.usage["in"] == 9 and err.value.usage["cost"] == pytest.approx((9 * 1.0 + 1 * 2.0) / 1e6)


# --- New campaign: models added by search but hidden (key not in .env) ------------------------------------------------
def test_catalog_reports_hidden_cloud(tmp_path, monkeypatch):
    """AC9f: an OpenRouter model added by search is hidden while OPENROUTER_API_KEY is unset, and /api/catalog says so
    (provider, key, count), so Add is never a silent dead end. With the key, it is listed with its $ prices and the
    count disappears. The model's snapshot label names it everywhere (model_labels)."""
    import json
    import shutil
    from app.api import catalog as C  # imported here, and this file runs after test_e2e.py: app.state loads after its fixture
    cfg, data = tmp_path / "config", tmp_path / "data"
    shutil.copytree(ROOT / "config", cfg)
    (cfg / "models.yaml").write_text("models: []\n", encoding="utf-8")  # no Ollama model: no call to Ollama
    data.mkdir()
    (data / "cloud-models.json").write_text(json.dumps([
        {"provider": "openrouter", "id": "vendor/live-x", "label": "Live X", "in_usd": 1.0, "out_usd": 2.0}]),
        encoding="utf-8")
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    monkeypatch.setenv("SCW_SECRET_KEY", "secret-test")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)
    monkeypatch.setattr(C, "settings", replace(get_settings(), config_dir=cfg, data_dir=data,
                                               prompts_dir=ROOT / "prompts", discover_models=False))
    r = C.catalog()
    assert r["hidden_cloud"] == [{"provider": "OpenRouter", "provider_id": "openrouter",
                                  "key_env": "OPENROUTER_API_KEY", "count": 1}]
    assert "vendor/live-x" not in {m["id"] for m in r["models"]}
    assert r["model_labels"]["vendor/live-x"] == "Live X"
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    r = C.catalog()
    assert r["hidden_cloud"] == []
    m = next(m for m in r["models"] if m["id"] == "vendor/live-x")
    assert m["cloud"] and m["provider"] == "OpenRouter" and (m["price_in"], m["price_out"]) == (1.0, 2.0)
