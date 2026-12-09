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
    assert err.value.usage == {"in": 1064, "out": 16384, "finish_reason": "length"}  # paid: the campaign records it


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
