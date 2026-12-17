"""API keys never reach a stored or shared text, even partly (review of PR #39): the key is redacted on the FULL text
before any cut (harness output tail, upstream error body), failed attempts keep their billed cost when a retry
succeeds, and every stored text (error, live error, deliverable files) is scrubbed. No network call is made."""
import asyncio
import json
import logging
import sys
from types import SimpleNamespace

import httpx
import pytest

from app import runner
from app.config import ROOT, Settings
from app.db import DB
from app.runner import RunResult, UsageCollector

OR_KEY = "sk-or-v1-" + "0123456789abcdef" * 4
SCW_KEY = "5c1e9f0a7b3d4e6f8a2b4c6d8e0f1a3b5c7d9e1f"  # no prefix rule: only the exact-value match can catch it
FRAGMENT = 12


def leaks(text: str, key: str) -> bool:
    """True when any FRAGMENT-character piece of the key is in the text."""
    return any(key[i:i + FRAGMENT] in text for i in range(len(key) - FRAGMENT + 1))


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("CONFIG_DIR", str(ROOT / "config"))
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    monkeypatch.setenv("SCW_SECRET_KEY", SCW_KEY)


def _settings(tmp_path, **kw) -> Settings:
    return Settings(data_dir=tmp_path, config_dir=ROOT / "config", prompts_dir=tmp_path, max_parallel=1,
                    request_timeout=5, temperature=0, proxy_public_url="", keep_workdirs=False,
                    **{"retries": 0, **kw})


# --- Harness output: the tail kept in the error starts inside the key ------------------------------------------------
@pytest.mark.parametrize("key", [OR_KEY, SCW_KEY])
@pytest.mark.parametrize("output,exit_code,tail", [("text", 3, 500), ("result-json", 0, 300)])
def test_harness_output_tail_never_keeps_part_of_a_key(tmp_path, monkeypatch, key, output, exit_code, tail):
    """The key starts 20 characters before the kept tail: cut first, the prefix and exact-value matches both missed."""
    script = tmp_path / "agent.py"  # the key starts tail + 20 characters before the end of the output
    script.write_text(f"import sys\nprint('x' * 50 + {key!r} + 'y' * {tail + 20 - len(key)}, end='')\n"
                      f"sys.exit({exit_code})\n")
    harness = {"id": "fake", "type": "cli", "command": [sys.executable, str(script)], "output": output}
    with pytest.raises(RuntimeError) as err:
        asyncio.run(runner.run_cli(harness, {"id": "m", "api": "openai"}, "ctx", "p", _settings(tmp_path), "k",
                                   UsageCollector()))
    assert not leaks(str(err.value), key) and "[redacted key]" in str(err.value)


# --- Upstream error bodies: the cap falls inside the key ---------------------------------------------------------------
def _fake_client(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(runner.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


S = SimpleNamespace(temperature=0, request_timeout=10)


@pytest.mark.parametrize("key", [OR_KEY, SCW_KEY])
@pytest.mark.parametrize("as_json", [False, True])
def test_direct_error_body_never_keeps_part_of_a_key(monkeypatch, key, as_json):
    text = "a" * (runner.MAX_ERROR_CHARS - 20) + key + " tail"
    resp = httpx.Response(500, json={"error": {"message": text}}) if as_json else httpx.Response(500, text=text)
    _fake_client(monkeypatch, lambda req: resp)
    with pytest.raises(RuntimeError) as err:
        asyncio.run(runner.run_direct({"id": "m", "base_url": "http://fake/v1", "api_key": "x"}, "c", "p", S))
    assert not leaks(str(err.value), key)


def test_mid_stream_error_message_never_keeps_part_of_a_key(monkeypatch):
    msg = "a" * (runner.MAX_ERROR_CHARS - 20) + SCW_KEY
    body = f"data: {json.dumps({'error': {'code': 502, 'message': msg}})}\n\ndata: [DONE]\n\n"
    _fake_client(monkeypatch, lambda req: httpx.Response(200, text=body))
    with pytest.raises(RuntimeError) as err:
        asyncio.run(runner.run_direct({"id": "m", "base_url": "http://fake/v1", "api_key": "x"}, "c", "p", S))
    assert not leaks(str(err.value), SCW_KEY)


def test_ollama_error_body_never_keeps_part_of_a_key(monkeypatch):
    text = "a" * 480 + SCW_KEY

    def handler(req):
        if not json.loads(req.content).get("stream"):  # warm-up call
            return httpx.Response(200, json={})
        return httpx.Response(500, text=text)
    _fake_client(monkeypatch, handler)
    with pytest.raises(RuntimeError) as err:
        asyncio.run(runner.run_ollama({"id": "m", "ollama_url": "http://fake"}, "c", "p", S))
    assert not leaks(str(err.value), SCW_KEY)


# --- secret_env_names with a catalog that fails to load ---------------------------------------------------------------
def test_broken_catalog_still_strips_and_scrubs_the_fixed_keys(monkeypatch, caplog):
    from app import cloud
    from app.share import scrub_secrets

    def broken(s):
        raise ValueError("cloud-catalog.yaml: bad YAML")
    monkeypatch.setattr(cloud, "providers", broken)
    monkeypatch.setattr(runner, "_CATALOG_WARNED", [])
    with caplog.at_level(logging.WARNING, logger="app.runner"):
        names = runner.secret_env_names()
        for _ in range(3):  # called on every redaction: warned once, not on every error
            runner.secret_env_names()
    assert {"OPENROUTER_API_KEY", "SCW_SECRET_KEY", "UPSTREAM_API_KEY"} <= names
    assert sum("cloud-catalog" in r.getMessage() for r in caplog.records) == 1  # logged once, not silent
    env = runner.child_env()
    assert not {"OPENROUTER_API_KEY", "SCW_SECRET_KEY"} & set(env)
    assert OR_KEY not in json.dumps(env) and SCW_KEY not in json.dumps(env)
    assert scrub_secrets(f"{OR_KEY} {SCW_KEY}") == "[redacted key] [redacted key]"


# --- Campaign storage: retries, live error, files -----------------------------------------------------------------------
@pytest.fixture()
def camp(tmp_path, monkeypatch):
    import app.campaigns as C
    db = DB(tmp_path / "bench.sqlite")
    db.execute("INSERT INTO campaigns (id, name, created_at, status, prompts_version, config_json) "
               "VALUES (1, 'paid', '2026-12-17', 'done', 'v', '{}')")
    manager = C.CampaignManager(db, _settings(tmp_path, retries=1), UsageCollector())
    model = {"id": "vendor/x", "api": "openai", "price_in_per_mtok": 1.0, "price_out_per_mtok": 2.0}
    prompt = {"id": "support-ticket", "prompt": "p", "checks": []}

    def attempt(*outcomes, harness=None, live=None, before=None):
        calls = iter(outcomes)

        async def fake(*a, **kw):
            nxt = next(calls)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        monkeypatch.setattr(C, "run_direct", fake)
        monkeypatch.setattr(C, "run_cli", fake)
        rid = db.execute("INSERT INTO runs (campaign_id, model, harness, prompt_id, domain, repetition, status) "
                         "VALUES (1, 'vendor/x', 'direct', 'support-ticket', 'support', 1, 'pending')")
        live = {} if live is None else live
        asyncio.run(manager._attempts({"id": rid, "repetition": 1, **(before or {})}, rid, model,
                                      harness or {"id": "direct", "type": "direct"}, prompt, "ctx", live,
                                      lambda **u: None))
        return db.one("SELECT * FROM runs WHERE id=?", (rid,))
    return attempt


def _failed(msg: str, **usage) -> RuntimeError:
    e = RuntimeError(msg)
    e.usage = usage
    return e


def test_retry_keeps_the_cost_billed_by_the_failed_attempt(camp):
    """retries=1: attempt 1 fails mid-stream after billing $0.03, attempt 2 answers for $0.02: the run cost $0.05."""
    row = camp(_failed("upstream error: provider went away", **{"in": 100, "out": 800, "cost": 0.03}),
               RunResult("answer", 1.0, 0.1, 120, 40, False, {"cost_usd": 0.02}))
    assert row["status"] == "success" and row["attempts"] == 2
    assert row["cost_usd"] == pytest.approx(0.05)
    # Tokens describe the answer itself (length and speed statistics), not the failed attempt.
    assert (row["tokens_in"], row["tokens_out"]) == (120, 40)


def test_retry_without_a_billed_failure_stores_the_answer_alone(camp):
    row = camp(_failed("connection refused"), RunResult("answer", 1.0, 0.1, 120, 40, False, {"cost_usd": 0.02}))
    assert row["cost_usd"] == pytest.approx(0.02) and (row["tokens_in"], row["tokens_out"]) == (120, 40)


def test_rerun_of_a_failed_run_keeps_its_earlier_spend(camp):
    """"Re-run the failed runs" resets the status, not what the earlier attempts billed: a re-run that fails again
    adds to it, one that succeeds adds it to the answer's cost (its tokens stay the answer's)."""
    before = {"tokens_in": 300, "tokens_out": 900, "cost_usd": 0.04}
    row = camp(_failed("upstream error", **{"in": 100, "out": 800, "cost": 0.03}), before=before)
    assert row["status"] == "error"
    assert (row["tokens_in"], row["tokens_out"], row["cost_usd"]) == (400, 1700, pytest.approx(0.07))
    row = camp(_failed("upstream error", **{"in": 100, "out": 800, "cost": 0.03}),
               RunResult("answer", 1.0, 0.1, 120, 40, False, {"cost_usd": 0.02}), before=before)
    assert row["status"] == "success" and row["cost_usd"] == pytest.approx(0.09)
    assert (row["tokens_in"], row["tokens_out"]) == (120, 40)


def test_live_error_is_scrubbed(camp):
    """The error shown live (campaign follow-up) is scrubbed like the stored one."""
    live = {}
    row = camp(_failed(f"boom {OR_KEY}"), _failed(f"again {SCW_KEY}"), live=live)
    assert row["status"] == "error"
    assert not leaks(live["last_error"], SCW_KEY) and "[redacted key]" in live["last_error"]
    assert not leaks(row["error"], OR_KEY) and not leaks(row["error"], SCW_KEY)


def test_deliverable_files_are_scrubbed_before_storing(camp):
    """A harness agent can write the key into a file it delivers: files_json is scrubbed like the answer."""
    files = {"index.html": f"<p>{OR_KEY}</p>", ".env": f"SCW_SECRET_KEY={SCW_KEY}"}
    row = camp(RunResult("done", 1.0, 0.1, 10, 5, False, {"files": files}),
               harness={"id": "fake", "type": "cli"})
    assert row["status"] == "success" and row["files_json"]
    assert not leaks(row["files_json"], OR_KEY) and not leaks(row["files_json"], SCW_KEY)
    assert json.loads(row["files_json"])["files"]["index.html"] == "<p>[redacted key]</p>"
