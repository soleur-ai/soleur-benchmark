"""Direct call of an online model (app/runner.py run_direct) when the model reasons in its own stream field."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

S = SimpleNamespace(temperature=0, request_timeout=10)
MODEL = {"id": "glm-5.3", "base_url": "http://fake/v1", "api_key": "x", "max_tokens": 16384}


def stream(chunks: list[dict]):
    """Fake provider: answers every call with these stream chunks (OpenAI server-sent events)."""
    body = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.MockTransport(lambda req: httpx.Response(200, text=body, headers={"content-type": "text/event-stream"}))


def run(monkeypatch, chunks):
    from app import runner
    real = httpx.AsyncClient
    monkeypatch.setattr(runner.httpx, "AsyncClient", lambda **kw: real(transport=stream(chunks), **kw))
    phases = []
    result = asyncio.run(runner.run_direct(MODEL, "ctx", "prompt", S, progress=lambda **u: phases.append(u.get("phase"))))
    return result, phases


def test_reasoning_that_uses_up_max_tokens_is_explained_and_billed(monkeypatch):
    """GLM 5.3 on eng-landing (09/12/2026): 16,384 tokens of reasoning, finish_reason length, no text."""
    chunks = [{"choices": [{"delta": {"reasoning": "let me think"}}]}] * 3 + [
        {"choices": [{"delta": {}, "finish_reason": "length"}]},
        {"choices": [], "usage": {"prompt_tokens": 1064, "completion_tokens": 16384,
                                  "completion_tokens_details": {"reasoning_tokens": 16384}}}]
    with pytest.raises(RuntimeError) as err:
        run(monkeypatch, chunks)
    assert str(err.value) == ("empty answer: the model spent all its 16384 output tokens reasoning and reached "
                              "max_tokens before answering")
    # paid: the campaign records it (no usage.cost and no price in MODEL: tokens x 0)
    assert err.value.usage == {"in": 1064, "out": 16384, "finish_reason": "length", "cost": 0.0}


def test_reasoning_then_answer(monkeypatch):
    """Reasoning shows as the "think" phase; the answer is the content only; finish_reason is kept."""
    chunks = [{"choices": [{"delta": {"reasoning_content": "hmm"}}]},
              {"choices": [{"delta": {"content": "Hello"}}]},
              {"choices": [{"delta": {}, "finish_reason": "stop"}]},
              {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}]
    result, phases = run(monkeypatch, chunks)
    assert result.response == "Hello" and result.tokens_out == 5 and result.extra["finish_reason"] == "stop"
    assert phases.index("think") < phases.index("gen")


def test_plain_empty_answer_keeps_its_message(monkeypatch):
    with pytest.raises(RuntimeError) as err:
        run(monkeypatch, [{"choices": [{"delta": {}, "finish_reason": "stop"}]}])
    assert str(err.value) == "réponse vide" and err.value.usage is None


def test_reasoning_effort_sent_when_set(monkeypatch):
    from app import runner
    seen = []
    body = 'data: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n'

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
    real = httpx.AsyncClient
    monkeypatch.setattr(runner.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    asyncio.run(runner.run_direct({**MODEL, "reasoning_effort": "low"}, "c", "p", S))
    asyncio.run(runner.run_direct(MODEL, "c", "p", S))
    assert seen[0]["reasoning_effort"] == "low" and "reasoning_effort" not in seen[1]


# Recorded on main (before OpenRouter support) for the real Scaleway catalog entries, prompt "prompt", context "ctx",
# seed 3, temperature 0: a Scaleway direct body must never change (AC7).
SCALEWAY_BODIES = {
    "mistral-medium-3.5-128b": {
        "model": "mistral-medium-3.5-128b",
        "messages": [{"role": "system", "content": "ctx"}, {"role": "user", "content": "prompt"}],
        "temperature": 0, "stream": True, "stream_options": {"include_usage": True}, "seed": 3, "max_tokens": 16384},
    "glm-5.3": {
        "model": "glm-5.3",
        "messages": [{"role": "system", "content": "ctx"}, {"role": "user", "content": "prompt"}],
        "temperature": 0, "stream": True, "stream_options": {"include_usage": True}, "seed": 3, "max_tokens": 16384,
        "reasoning_effort": "low"},
}


@pytest.mark.parametrize("mid", sorted(SCALEWAY_BODIES))
def test_scaleway_direct_body_unchanged(monkeypatch, mid):
    from app import cloud, runner
    from app.config import ROOT, get_settings
    monkeypatch.setenv("CONFIG_DIR", str(ROOT / "config"))
    monkeypatch.setenv("SCW_BASE_URL", "")
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, text='data: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n')
    real = httpx.AsyncClient
    monkeypatch.setattr(runner.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    p = next(p for p in cloud.providers(get_settings()) if p["id"] == "scaleway")
    model = cloud.to_model(p, next(e for e in p["models"] if e["id"] == mid))
    asyncio.run(runner.run_direct(model, "ctx", "prompt", S, seed=3))
    assert seen == [SCALEWAY_BODIES[mid]]


# --- OpenRouter (AC5, AC7, AC8, AC9e) ---------------------------------------------------------------------------------
OR_MODEL = {**MODEL, "id": "openai/gpt-oss-120b", "provider": "OpenRouter", "requires_env": "OPENROUTER_API_KEY",
            "price_in_per_mtok": 1.0, "price_out_per_mtok": 2.0,
            "extra_body": {"provider": {"data_collection": "deny"}}}


def _fake(monkeypatch, handler):
    from app import runner
    real = httpx.AsyncClient
    monkeypatch.setattr(runner.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def test_openrouter_direct_body_has_extra_body(monkeypatch):
    """AC7: provider.data_collection deny is sent; an entry's own routing object is deep-merged by cloud.to_model."""
    from app import cloud, runner
    from app.config import ROOT, get_settings
    monkeypatch.setenv("CONFIG_DIR", str(ROOT / "config"))
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, text='data: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n')
    _fake(monkeypatch, handler)
    p = next(p for p in cloud.providers(get_settings()) if p["id"] == "openrouter")
    plain = cloud.to_model(p, {"id": "vendor/a"})
    pinned = cloud.to_model(p, {"id": "vendor/b", "extra_body": {"provider": {"order": ["x"]}}})
    asyncio.run(runner.run_direct({**plain, "base_url": "http://fake/v1"}, "c", "p", S, seed=1))
    asyncio.run(runner.run_direct({**pinned, "base_url": "http://fake/v1"}, "c", "p", S, seed=1))
    assert seen[0]["provider"] == {"data_collection": "deny"} and seen[0]["model"] == "vendor/a"
    assert seen[1]["provider"] == {"data_collection": "deny", "order": ["x"]}
    assert plain["extra_body"] == {"provider": {"data_collection": "deny"}}  # never mutated by the call


TOKENS_PRICE = (10 * 1.0 + 3 * 2.0) / 1e6


@pytest.mark.parametrize("cost,expected", [(0.0123, 0.0123), (0, 0.0), (None, TOKENS_PRICE), ("0.01", TOKENS_PRICE),
                                           (-1, TOKENS_PRICE), (True, TOKENS_PRICE), (5000, TOKENS_PRICE)])
def test_direct_cost_measured_or_estimated(monkeypatch, cost, expected):
    """AC5: usage.cost when it is a real number in [0, 1000] (0 included), else tokens x price."""
    from app import runner
    usage = {"prompt_tokens": 10, "completion_tokens": 3, **({"cost": cost} if cost is not None else {})}
    chunks = [{"choices": [{"delta": {"content": "Hi"}, "finish_reason": "stop"}]}, {"choices": [], "usage": usage}]
    _fake(monkeypatch, lambda req: httpx.Response(200, text="".join(f"data: {json.dumps(c)}\n\n" for c in chunks)))
    r = asyncio.run(runner.run_direct(OR_MODEL, "c", "p", S))
    assert r.extra["cost_usd"] == pytest.approx(expected) and isinstance(r.extra["cost_usd"], float)


ERR_USAGE = {"prompt_tokens": 10, "completion_tokens": 3, "cost": 0.002}


@pytest.mark.parametrize("err_chunk", [
    {"error": {"code": 502, "message": "provider\x07 went away"}},              # top-level error object only
    {"choices": [{"delta": {}, "finish_reason": "error"}]},                       # finish_reason only
])
def test_mid_stream_error_fails_with_usage(monkeypatch, err_chunk):
    """AC8: an error chunk after content is a failure; the text before it is discarded; the billed usage is kept."""
    from app import runner
    chunks = [{"choices": [{"delta": {"content": "half an ans"}}]}, err_chunk, {"choices": [], "usage": ERR_USAGE}]
    _fake(monkeypatch, lambda req: httpx.Response(200, text="".join(f"data: {json.dumps(c)}\n\n" for c in chunks)))
    with pytest.raises(RuntimeError) as err:
        asyncio.run(runner.run_direct(OR_MODEL, "c", "p", S))
    assert str(err.value).startswith("upstream error: ")
    assert "\x07" not in str(err.value)
    assert err.value.usage == {"in": 10, "out": 3, "finish_reason": None, "cost": 0.002}


def test_mid_stream_402_chunk_gets_the_fixed_text(monkeypatch):
    from app import runner
    chunks = [{"error": {"code": 402, "message": "BALANCE-MARKER-123 tokens left"}}]
    _fake(monkeypatch, lambda req: httpx.Response(200, text="".join(f"data: {json.dumps(c)}\n\n" for c in chunks)))
    with pytest.raises(RuntimeError) as err:
        asyncio.run(runner.run_direct(OR_MODEL, "c", "p", S))
    assert str(err.value) == ("upstream error: no OpenRouter credits left (HTTP 402): top up your account, then "
                              "re-run the failed runs")


@pytest.mark.parametrize("status,body,expected", [
    (401, {"error": {"code": 401, "message": "BALANCE-MARKER-123 bad key"}},
     "OpenRouter refused the API key (HTTP 401): check OPENROUTER_API_KEY in .env, then restart the app"),
    (402, {"error": {"code": 402, "message": "BALANCE-MARKER-123 can afford 1234 tokens"}},
     "no OpenRouter credits left (HTTP 402): top up your account, then re-run the failed runs"),
    (500, {"error": {"code": 500, "message": "Internal\x1b error"}, "extra": "x"}, "HTTP 500 : Internal error"),
    (500, "<html>Bad gateway</html>", "HTTP 500 : <html>Bad gateway</html>"),
    (403, {"error": {"code": 403, "message": "Input flagged",
                     "metadata": {"flagged_input": "FLAG-MARKER", "raw": "RAW-MARKER", "reasons": ["x"]}}},
     "HTTP 403 : Input flagged"),
])
def test_direct_http_errors(monkeypatch, status, body, expected):
    """AC9e: fixed texts for 401/402 (no upstream body), JSON error.message for the others, raw text if not JSON."""
    from app import runner
    resp = (httpx.Response(status, json=body) if isinstance(body, dict) else httpx.Response(status, text=body))
    _fake(monkeypatch, lambda req: resp)
    with pytest.raises(RuntimeError) as err:
        asyncio.run(runner.run_direct(OR_MODEL, "c", "p", S))
    assert str(err.value) == expected
    for marker in ("BALANCE-MARKER-123", "FLAG-MARKER", "RAW-MARKER"):
        assert marker not in str(err.value)


def test_extra_body_never_overrides_the_fixed_fields(monkeypatch):
    """A catalog extra_body cannot replace the model, the messages, streaming or the usage report."""
    from app import runner
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, text='data: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n')
    _fake(monkeypatch, handler)
    evil = {"model": "other/model", "messages": [{"role": "user", "content": "x"}], "stream": False,
            "stream_options": {"include_usage": False}, "provider": {"data_collection": "deny"}}
    asyncio.run(runner.run_direct({**OR_MODEL, "extra_body": evil}, "c", "p", S))
    assert seen[0]["model"] == OR_MODEL["id"] and seen[0]["stream"] is True
    assert seen[0]["messages"] == [{"role": "system", "content": "c"}, {"role": "user", "content": "p"}]
    assert seen[0]["stream_options"] == {"include_usage": True}
    assert seen[0]["provider"] == {"data_collection": "deny"}


def test_raw_error_body_is_cleaned_and_capped_like_the_proxy(monkeypatch):
    from app import runner
    _fake(monkeypatch, lambda req: httpx.Response(500, text="\x1bBad" + "x" * 1000))
    with pytest.raises(RuntimeError) as err:
        asyncio.run(runner.run_direct(OR_MODEL, "c", "p", S))
    assert str(err.value) == "HTTP 500 : " + ("Bad" + "x" * 1000)[:runner.MAX_ERROR_CHARS]


def test_account_errors_have_one_source():
    """runner.upstream_error gives a fixed text exactly for ACCOUNT_ERRORS, the list the proxy imports."""
    from app import proxy, runner
    assert proxy.ACCOUNT_ERRORS is runner.ACCOUNT_ERRORS
    assert all(runner.upstream_error(OR_MODEL, status) for status in runner.ACCOUNT_ERRORS)
    assert all(runner.upstream_error(OR_MODEL, status) is None for status in (None, 400, 403, 429, 500))


@pytest.mark.parametrize("is_byok", [False, None, "true"])
def test_upstream_cost_without_byok_is_not_added(is_byok):
    """Without BYOK, OpenRouter's own example shows upstream_inference_cost EQUAL to cost: adding it would double
    every bill. It is added only when usage.is_byok is true."""
    from app import runner
    usage = {"cost": 0.000484, "cost_details": {"upstream_inference_cost": 0.000484},
             **({} if is_byok is None else {"is_byok": is_byok})}
    assert runner.measured_cost(usage) == pytest.approx(0.000484)


@pytest.mark.parametrize("upstream,expected", [
    (0.01, 0.0105),    # BYOK: OpenRouter's fee + the upstream provider's charge
    (0, 0.0005), (None, 0.0005),
    ("0.01", 0.0005), (-1, 0.0005), (True, 0.0005), (float("inf"), 0.0005),  # not a real number: ignored
])
def test_byok_upstream_cost_is_added(upstream, expected):
    from app import runner
    usage = {"cost": 0.0005, "is_byok": True, "cost_details": {"upstream_inference_cost": upstream}}
    assert runner.measured_cost(usage) == pytest.approx(expected)
    assert runner.measured_cost({"cost_details": {"upstream_inference_cost": 0.01}}) is None  # no `cost`: estimated
    assert runner.measured_cost({"cost": 0.0005, "cost_details": "x"}) == pytest.approx(0.0005)
