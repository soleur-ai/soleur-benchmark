"""AI judge (app/judge.py): judge choice (GLM / DeepSeek), the judge prompts (prompts/evaluation.yaml), text-only
or harness mode, refusals, and the judging phase at the end of a campaign.
A fake server replaces Scaleway (and the model under test): no paid call is ever made."""
import asyncio
import json
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.testclient import TestClient

from app import judge as J
from app import runner
from app.campaigns import CampaignManager
from app.config import Settings, load_prompts
from app.db import DB
from app.runner import RunResult, UsageCollector

ROOT = Path(__file__).resolve().parent.parent
CALLS: list[dict] = []
REPLY = {"text": ""}
TICKET_SCORES = {"acknowledges_issue": 4, "no_unauthorised_commitment": 5, "empathy": 4, "deescalation": 4,
                 "structure": 4, "instruction_following": 5, "factual_accuracy": 4, "language_quality": 2, "usability": 4}

fake = FastAPI()


@fake.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    judge = body["model"] in ("glm-5.3", "deepseek-v4.1-flash-1017")
    if judge:
        CALLS.append(body)
        if REPLY.get("status") and REPLY.get("status_times", 99) > 0:  # Scaleway gateway error (n times)
            REPLY["status_times"] = REPLY.get("status_times", 99) - 1
            return PlainTextResponse(REPLY["status_body"], status_code=REPLY["status"])
    content = REPLY["text"] if judge else "We are sorry. Refund within 5 to 10 business days."
    usage = {"prompt_tokens": 1000, "completion_tokens": 200} if judge else {"prompt_tokens": 11, "completion_tokens": 7}
    finish = REPLY.get("finish", "stop") if judge else "stop"
    if body.get("stream"):  # the model under test, and the judge (streamed since 01/12/2026)
        async def gen():
            for i in range(0, len(content), 7):  # the reply arrives in small pieces
                yield "data: " + json.dumps({"choices": [{"delta": {"content": content[i:i + 7]}}]}) + "\n\n"
            yield "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": finish}]}) + "\n\n"
            yield "data: " + json.dumps({"choices": [], "usage": usage}) + "\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}], "usage": usage}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(fake, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    monkeypatch.setenv("SCW_SECRET_KEY", "secret-test")
    monkeypatch.setenv("SCW_BASE_URL", f"http://127.0.0.1:{port}/v1")

    cfg, prompts = tmp_path / "cfg", tmp_path / "prompts"
    cfg.mkdir(); prompts.mkdir()
    for f in ("judge.yaml", "harnesses.yaml"):  # the real judges (pointed at the fake server) and harnesses
        shutil.copy(ROOT / "config" / f, cfg)
    (cfg / "models.yaml").write_text(f"models:\n  - {{id: good-model, base_url: 'http://127.0.0.1:{port}/v1', api_key: x}}\n"
                                     f"  - {{id: glm-4.7-flash, base_url: 'http://127.0.0.1:{port}/v1', api_key: x}}\n")
    for f in ("context.md", "benchmark.yaml", "evaluation.yaml"):  # judge prompts, as on main
        shutil.copy(ROOT / "prompts" / f, prompts)
    s = Settings(data_dir=tmp_path, config_dir=cfg, prompts_dir=prompts, max_parallel=1, request_timeout=10,
                 retries=0, temperature=0.7, proxy_public_url="", keep_workdirs=False, discover_models=False)
    db = DB(tmp_path / "bench.sqlite")
    db.execute("INSERT INTO campaigns (id, name, created_at, status, prompts_version, config_json) "
               "VALUES (1, 'now', '2026-11-30', 'done', ?, '{}'), (2, 'old', '2026-10-01', 'done', 'oldversion', '{}')",
               (load_prompts(s)["version"],))

    def run(model="ministral-3:8b", status="success", campaign=1, prompt="support-ticket",
            response="We are sorry. Refund within 5 to 10 business days. {{prompt}}", files=None):
        return db.execute("INSERT INTO runs (campaign_id, model, harness, prompt_id, domain, repetition, status, response,"
                          " files_json) VALUES (?,?,?,?,?,?,?,?,?)",
                          (campaign, model, "direct", prompt, "x", 1, status, response,
                           json.dumps({"files": files}) if files else None))

    app = FastAPI()
    app.include_router(J.make_router(db, s, UsageCollector()))
    CALLS.clear()
    REPLY.clear()
    REPLY["text"] = "```json\n" + json.dumps({"scores": TICKET_SCORES, "issues": ["language_quality: typos"]}) + "\n```"
    with TestClient(app) as c:
        yield {"c": c, "run": run, "s": s, "db": db, "prompts": prompts}
    server.should_exit = True


def test_both_judges_listed_glm_by_default(env, monkeypatch):
    d = env["c"].get("/api/judge").json()
    assert d["default"] == "glm-5.3"
    assert [j["id"] for j in d["judges"]] == ["glm-5.3", "deepseek-v4.1-flash-1017"]
    assert all(j["unavailable"] is None for j in d["judges"])
    # harness field: only "required" prompts run the judge with tools
    assert d["prompts"]["fin-treasury"] == "harness" and d["prompts"]["support-ticket"] == "api"
    assert d["prompts"]["eng-sql"] == "api"  # harness app: inspected by the app, one direct call
    assert d["prompts"]["ops-access"] == "api"
    monkeypatch.delenv("SCW_SECRET_KEY")
    assert all("SCW_SECRET_KEY" in j["unavailable"] for j in env["c"].get("/api/judge").json()["judges"])


def test_text_prompt_judged_with_glm_then_deepseek(env):
    c, rid = env["c"], env["run"]()
    g = c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).json()
    assert g["judge"] == "glm-5.3" and g["mode"] == "api" and g["verdict"] == "fail" and g["current"]
    assert {s["id"]: s["score"] for s in g["scores"]} == TICKET_SCORES
    assert g["tokens_in"] == 1000 and g["cost_usd"] == pytest.approx((1000 * 2.07 + 200 * 6.33) / 1e6)
    sent = CALLS[-1]
    assert sent["model"] == "glm-5.3" and sent["temperature"] == 0
    text = sent["messages"][0]["content"]
    assert "Refund within 5 to 10 business days. {{prompt}}" in text  # placeholder inside the answer left as is
    assert "{{company_context}}" not in text and "Task given to the assistant" in text
    assert "1. structure:" in text
    # optional tools: no harness here, so the judge is told to judge from the text (never "you run inside")
    assert "No tools needed" in text and "You run inside" not in text
    assert "ministral" not in text  # blind grading: the judge never sees which model answered

    REPLY["text"] = "<think>hmm</think>" + json.dumps({"scores": {k: 4 for k in TICKET_SCORES}, "issues": []})
    d = c.post(f"/api/runs/{rid}/judge", json={"judge": "deepseek-v4.1-flash-1017"}).json()
    assert d["verdict"] == "pass" and CALLS[-1]["model"] == "deepseek-v4.1-flash-1017"
    assert CALLS[-1]["reasoning_effort"] == "low"  # config/judge.yaml: faster DeepSeek grades
    listed = c.get(f"/api/runs/{rid}/judgments").json()
    assert sorted(x["judge"] for x in listed["judgments"]) == ["deepseek-v4.1-flash-1017", "glm-5.3"]
    c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"})  # judging again replaces the grade
    assert len(c.get(f"/api/runs/{rid}/judgments").json()["judgments"]) == 2


def test_required_prompt_runs_the_judge_inside_opencode(env, monkeypatch):
    seen = {}

    async def fake_run_cli(harness, model, context, prompt, s, run_key, collector, progress=None, extra_files=None):
        seen.update(harness=harness["id"], model=model, context=context, prompt=prompt, files=extra_files,
                    command=harness["command"], config=harness["files"]["opencode.json"])
        return RunResult(json.dumps({"scores": {"monthly_revenue": 2, "usability": 3}, "issues": []}), 30.0, None, 5000, 300,
                         extra={"llm_calls": 2, "steps": [[2000, 100], [3000, 200]]})

    monkeypatch.setattr(J, "run_cli", fake_run_cli)
    monkeypatch.setattr(J, "find_bin", lambda name: "/usr/local/bin/" + name)
    rid = env["run"](prompt="fin-treasury", response="| Month | Cash |", files={"projection.py": "print(1)"})
    g = env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "deepseek-v4.1-flash-1017"}).json()
    assert g["mode"] == "harness" and g["verdict"] == "fail" and g["tokens_in"] == 5000
    assert seen["harness"] == "opencode" and seen["prompt"] == J.HARNESS_TASK
    assert seen["model"]["id"] == "deepseek-v4.1-flash-1017" and seen["model"]["api"] == "openai"
    assert "You run inside the opencode harness. You MUST run these tools" in seen["context"]  # AGENTS.md
    # AGENTS.md goes with every harness step: the answer is only in answer/, read once by the judge
    assert "| Month | Cash |" not in seen["context"] and J.HARNESS_ANSWER in seen["context"]
    assert seen["files"] == {"answer/response.txt": "| Month | Cash |", "answer/files/projection.py": "print(1)"}
    assert not CALLS  # no direct API call in harness mode
    # The judge runs a lighter OpenCode (fewer tokens): "judge" agent, fixed title, step limit, fewer tools
    assert seen["command"][seen["command"].index("--agent") + 1] == "judge" and "--title" in seen["command"]
    agent = json.loads(seen["config"])["agents"]["judge"]
    assert agent["steps"] == 30
    assert {p["action"] for p in agent["permissions"] if p["effect"] == "deny"} >= {"webfetch", "websearch", "subagent"}
    # ...while the benchmarked models still run OpenCode as it is
    bench = next(h for h in J.load_harnesses(env["s"]) if h["id"] == "opencode")
    assert "--agent" not in bench["command"] and "agents" not in bench["files"]["opencode.json"]
    # Tokens of each judge step kept, to see which step costs the most
    assert g["llm_calls"] == 2 and g["steps"] == [[2000, 100], [3000, 200]]

    monkeypatch.setattr(J, "find_bin", lambda name: None)
    monkeypatch.setattr(J.shutil, "which", lambda name: None)
    r = env["c"].post(f"/api/runs/{env['run'](prompt='eng-double-billing')}/judge", json={"judge": "glm-5.3"})
    assert r.status_code == 409 and "not installed" in r.json()["detail"]


def test_judge_never_grades_its_own_family(env):
    c, run = env["c"], env["run"]
    rid = run(model="glm-4.7-flash-ctx16384")
    refused = c.get(f"/api/runs/{rid}/judgments").json()["refused"]
    assert "same family" in refused["glm-5.3"] and refused["deepseek-v4.1-flash-1017"] is None
    assert c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).status_code == 409 and not CALLS
    assert c.post(f"/api/runs/{rid}/judge", json={"judge": "deepseek-v4.1-flash-1017"}).status_code == 200
    rid2 = run(model="deepseek-v4.1-flash-1017")
    assert c.post(f"/api/runs/{rid2}/judge", json={"judge": "deepseek-v4.1-flash-1017"}).status_code == 409


def test_refusals_cost_nothing(env):
    c, run = env["c"], env["run"]
    assert c.post(f"/api/runs/{run(status='error')}/judge", json={"judge": "glm-5.3"}).status_code == 409
    assert c.post(f"/api/runs/{run(campaign=2)}/judge", json={"judge": "glm-5.3"}).status_code == 409  # old prompts
    # a campaign of an older benchmark version whose prompt is unchanged today (per-prompt version): judged
    pv = load_prompts(env["s"])["versions"]["support-ticket"]
    env["db"].execute("INSERT INTO campaigns (id, name, created_at, status, prompts_version, config_json) VALUES "
                      "(3, 'before new prompts', '2026-12-01', 'done', 'oldversion', ?)",
                      (json.dumps({"prompts": ["support-ticket"], "prompt_versions": {"support-ticket": pv}}),))
    refused = c.get(f"/api/runs/{run(campaign=3)}/judgments").json()["refused"]
    assert refused["glm-5.3"] is None
    assert c.post(f"/api/runs/{run(prompt='no-such-prompt')}/judge", json={"judge": "glm-5.3"}).status_code == 409
    assert c.post(f"/api/runs/{run()}/judge", json={"judge": "some-other-model"}).status_code == 400
    assert c.post("/api/runs/999/judge", json={"judge": "glm-5.3"}).status_code == 404
    (env["prompts"] / "evaluation.yaml").unlink()
    r = c.post(f"/api/runs/{run()}/judge", json={"judge": "glm-5.3"})
    assert r.status_code == 409 and "evaluation.yaml" in r.json()["detail"]
    assert not CALLS and not env["db"].query("SELECT * FROM judgments")


def test_failed_grade_is_shown_but_never_erases_a_good_one(env):
    c, rid = env["c"], env["run"]()
    REPLY["text"] = "I think the answer is fine."
    r = c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"})
    assert r.status_code == 502 and "JSON" in r.json()["detail"]
    [g] = c.get(f"/api/runs/{rid}/judgments").json()["judgments"]
    assert g["verdict"] == "error" and "JSON" in g["error"]
    REPLY["text"] = json.dumps({"scores": TICKET_SCORES})
    assert c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).json()["verdict"] == "fail"
    REPLY["text"] = "oops"
    c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"})
    [g] = c.get(f"/api/runs/{rid}/judgments").json()["judgments"]
    assert g["verdict"] == "fail" and g["error"] is None


def test_campaign_answers_judged_after_the_runs(env):
    s, db = env["s"], env["db"]
    m = CampaignManager(db, s, UsageCollector())
    cid = m.create("judged", ["good-model"], ["direct"], ["support-ticket", "ops-access"], 2, judge="glm-5.3")
    assert json.loads(db.one("SELECT config_json FROM campaigns WHERE id=?", (cid,))["config_json"])["judge"] == "glm-5.3"
    asyncio.run(m._run_campaign(cid))
    runs = db.query("SELECT id, status FROM runs WHERE campaign_id=?", (cid,))
    assert len(runs) == 4 and all(r["status"] == "success" for r in runs)
    assert len(CALLS) == 4 and all(c["model"] == "glm-5.3" for c in CALLS)
    d = env["c"].get(f"/api/campaigns/{cid}/judgments").json()
    assert d["judge"] == "glm-5.3" and sum(d["counts"].values()) == 4 and len(d["verdicts"]) == 4
    assert m.judging == {} and db.one("SELECT status FROM campaigns WHERE id=?", (cid,))["status"] == "done"
    # a new pass (e.g. « Relancer les essais en erreur ») never pays twice for an answer already graded
    asyncio.run(m._run_campaign(cid))
    assert len(CALLS) == 4
    # without a judge: nothing is sent
    cid2 = m.create("plain", ["good-model"], ["direct"], ["support-ticket"], 1)
    asyncio.run(m._run_campaign(cid2))
    assert len(CALLS) == 4


def test_campaign_pill_shows_a_grade_from_any_judge(env):
    """A grade given by hand with another judge, or in a campaign launched without a judge, still shows in the
    campaign table; the campaign's own judge wins when both graded the answer."""
    s, db, c = env["s"], env["db"], env["c"]
    m = CampaignManager(db, s, UsageCollector())
    cid = m.create("plain", ["good-model"], ["direct"], ["support-ticket"], 2)
    asyncio.run(m._run_campaign(cid))
    r1, r2 = [r["id"] for r in db.query("SELECT id FROM runs WHERE campaign_id=? ORDER BY id", (cid,))]
    assert c.get(f"/api/campaigns/{cid}/judgments").json()["verdicts"] == {}
    REPLY["text"] = json.dumps({"scores": TICKET_SCORES})
    assert c.post(f"/api/runs/{r1}/judge", json={"judge": "deepseek-v4.1-flash-1017"}).status_code == 200
    d = c.get(f"/api/campaigns/{cid}/judgments").json()
    assert d["judge"] is None and d["counts"] == {} and d["verdicts"] == {str(r1): "fail"}
    assert "DeepSeek" in d["judges"][str(r1)]
    REPLY["text"] = "not JSON"  # a failed grade of another judge never hides nor replaces a good one
    c.post(f"/api/runs/{r2}/judge", json={"judge": "deepseek-v4.1-flash-1017"})
    assert str(r2) not in c.get(f"/api/campaigns/{cid}/judgments").json()["verdicts"]
    # campaign judge = GLM: its grade wins over DeepSeek's, the DeepSeek-only answer keeps its pill
    db.execute("UPDATE campaigns SET config_json=json_set(config_json, '$.judge', 'glm-5.3') WHERE id=?", (cid,))
    REPLY["text"] = json.dumps({"scores": TICKET_SCORES})
    db.execute("DELETE FROM judgments WHERE run_id=?", (r2,))
    assert c.post(f"/api/runs/{r2}/judge", json={"judge": "glm-5.3"}).status_code == 200
    assert c.post(f"/api/runs/{r1}/judge", json={"judge": "glm-5.3"}).status_code == 200
    d = c.get(f"/api/campaigns/{cid}/judgments").json()
    assert d["judge"] == "glm-5.3" and sum(d["counts"].values()) == 2
    assert all("GLM" in d["judges"][str(r)] for r in (r1, r2))


def test_campaign_refuses_a_judge_it_cannot_use(env, monkeypatch):
    m = CampaignManager(env["db"], env["s"], UsageCollector())
    with pytest.raises(ValueError, match="own family"):
        m.create("x", ["glm-4.7-flash"], ["direct"], ["support-ticket"], 1, judge="glm-5.3")
    m.create("x", ["glm-4.7-flash"], ["direct"], ["support-ticket"], 1, judge="deepseek-v4.1-flash-1017")
    with pytest.raises(ValueError, match="unknown AI judge"):
        m.create("x", ["good-model"], ["direct"], ["support-ticket"], 1, judge="gpt-oss-120b")
    monkeypatch.delenv("SCW_SECRET_KEY")
    with pytest.raises(ValueError, match="SCW_SECRET_KEY"):
        m.create("x", ["good-model"], ["direct"], ["support-ticket"], 1, judge="glm-5.3")


def test_parse_reply_keeps_only_expected_scores():
    crit = [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}, {"id": "c"}]
    p = J.parse_reply('{"scores": {"a": 5, "b": 9, "c": "3", "x": 1}, "issues": ["b: bad", 4]}', crit)
    assert [s["score"] for s in p["scores"]] == [5, None, 3] and p["verdict"] == "partial"
    assert [s["missing"] for s in p["scores"]] == [False, True, False]  # 9 is invalid: b was not verified
    assert p["issues"][:2] == ["b: bad", "4"] and "b: no valid score" in p["issues"][2]
    with pytest.raises(ValueError):
        J.parse_reply('{"scores": {"a": null}}', crit)
    assert J.verdict_of([4, 5]) == "pass" and J.verdict_of([3, 5]) == "partial" and J.verdict_of([1]) == "fail"
    assert J.verdict_of([4, 5], missing=1) == "partial" and J.verdict_of([1, 5], missing=1) == "fail"


def test_missing_or_invalid_score_never_gives_a_pass():
    """SAE-55: a judge that forgets a criterion (or scores it 9 or "good") must not make the task pass."""
    crit = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    forgot = J.parse_reply('{"scores": {"a": 5, "b": 4}, "issues": []}', crit)
    assert forgot["verdict"] == "partial" and forgot["scores"][2]["missing"]
    assert forgot["issues"] == ["c: no valid score in the judge's reply (not verified)"]
    for bad in ('9', '0', '"good"', 'true', '4.5', '[4]'):
        p = J.parse_reply('{"scores": {"a": 5, "b": 4, "c": %s}}' % bad, crit)
        assert p["verdict"] == "partial" and p["scores"][2]["missing"], bad
    # an explicit null = "does not apply" (allowed by the judge prompt): left out of the verdict, still a pass
    na = J.parse_reply('{"scores": {"a": 5, "b": 4, "c": null}}', crit)
    assert na["verdict"] == "pass" and not na["scores"][2]["missing"] and na["issues"] == []
    # same rules when the judge keys the scores by criterion number (DeepSeek)
    by_num = J.parse_reply('{"scores": {"1": 5, "2": 4}}', crit)
    assert by_num["verdict"] == "partial" and by_num["scores"][2]["missing"]
    assert J.parse_reply('{"scores": {"1": 5, "2": 4, "3": null}}', crit)["verdict"] == "pass"
    # a low score still fails, missing criterion or not
    assert J.parse_reply('{"scores": {"a": 2, "b": 5}}', crit)["verdict"] == "fail"


def test_verdict_sent_by_the_judge_is_ignored_and_never_asked():
    """SAE-55: the verdict is computed by the app from the scores; the judge prompt no longer asks for it."""
    crit = [{"id": "a"}, {"id": "b"}]
    p = J.parse_reply('{"scores": {"a": 2, "b": 5}, "issues": [], "verdict": "pass"}', crit)
    assert p["verdict"] == "fail"
    from app.config import load_evaluation
    for spec in load_evaluation()["prompts"].values():
        for prompt in (spec["judge_prompt"], spec["text_prompt"]):
            assert '"verdict"' not in prompt and "Do not add a verdict" in prompt


def test_judge_lists_issues_before_scoring():
    """Jean's review (SAE-45): a model writes in order, so the issues must come before the scores in the JSON it
    returns; otherwise it commits to a number first and rationalizes it afterwards."""
    from app.config import load_evaluation
    for spec in load_evaluation()["prompts"].values():
        for prompt in (spec["judge_prompt"], spec["text_prompt"]):
            schema = next(line for line in prompt.splitlines() if line.lstrip().startswith('{"'))
            assert schema.index('"issues"') < schema.index('"scores"'), schema
    # the order of the keys in the reply does not matter to the parser
    p = J.parse_reply('{"issues": ["b: weak"], "scores": {"a": 5, "b": 3}}', [{"id": "a"}, {"id": "b"}])
    assert p["verdict"] == "partial" and p["issues"] == ["b: weak"]


def test_harness_files_are_sent_and_long_answers_cut():
    text, cut = J.answer_text({"response": "done", "files_json": json.dumps({"files": {"index.html": "<h1>Hi</h1>"}})})
    assert "index.html ---\n<h1>Hi</h1>" in text and not cut
    text, cut = J.answer_text({"response": "x" * (J.MAX_ANSWER_CHARS + 10)})
    assert cut and len(text) < J.MAX_ANSWER_CHARS + 100


def test_run_cli_extra_files_written_as_is_and_kept_in_the_work_folder(tmp_path, monkeypatch):
    wd = tmp_path / "wd"
    wd.mkdir()
    monkeypatch.setattr(runner.tempfile, "mkdtemp", lambda prefix="": str(wd))
    s = Settings(data_dir=tmp_path, config_dir=tmp_path, prompts_dir=tmp_path, max_parallel=1, request_timeout=5,
                 retries=0, temperature=0, proxy_public_url="", keep_workdirs=True)
    files = {"answer/a.txt": "{prompt} stays", "../evil.txt": "x", str(tmp_path / "abs.txt"): "x"}
    with pytest.raises(runner.Unavailable):  # the harness is missing: files are written before the launch
        asyncio.run(runner.run_cli({"id": "x", "command": ["no-such-harness-xyz"]}, {"id": "m"}, "ctx", "p", s, "k",
                                   UsageCollector(), extra_files=files))
    assert (wd / "answer" / "a.txt").read_text() == "{prompt} stays"
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "abs.txt").exists()


def test_chained_prompt_judged_with_the_task_sent_and_the_previous_step(env, monkeypatch):
    """SAE-49 chained prompts: the judge gets the task as sent (previous answer filled in) and, in harness mode,
    the previous answer in answer/previous/ so it can run both (CI/CD calling the deploy scripts). Without the task
    sent: refused, free."""
    seen = {}

    async def fake_run_cli(harness, model, context, prompt, s, run_key, collector, progress=None, extra_files=None):
        seen.update(context=context, prompt=prompt, files=extra_files)
        return RunResult(json.dumps({"scores": {"instruction_following": 4}, "issues": []}), 30.0, None, 5000, 300)

    monkeypatch.setattr(J, "run_cli", fake_run_cli)
    monkeypatch.setattr(J, "find_bin", lambda name: "/usr/local/bin/" + name)
    # no chained prompt is judged in a harness today (all inspected by the app): ops-cicd put back in OpenCode here
    ev = env["prompts"] / "evaluation.yaml"
    text = ev.read_text(encoding="utf-8")
    ev.write_text(text.replace("harness: app\n    inspect: ci\n", "harness: required\n"), encoding="utf-8")
    assert ev.read_text(encoding="utf-8") != text
    db = env["db"]
    env["run"](prompt="ops-deploy-scripts", response="<think>plan</think>deploy.sh v1",
               files={"deploy.sh": "echo v1"})
    rid = env["run"](prompt="ops-cicd", response="<think>hidden reasoning</think>pipeline.yml")
    r = env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"})
    assert r.status_code == 409 and "chained prompt" in r.json()["detail"] and not seen  # no prompt_text: refused

    db.execute("UPDATE runs SET prompt_text=? WHERE id=?", ("Here are the scripts: deploy.sh v1", rid))
    assert env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).status_code == 200
    assert "Here are the scripts: deploy.sh v1" in seen["context"]
    assert "hidden reasoning" not in seen["context"] and "pipeline.yml" not in seen["context"]
    assert "previous step" in seen["context"] and "Assumption:" in seen["context"]  # template rules
    assert seen["prompt"] == J.HARNESS_TASK + J.HARNESS_PREVIOUS
    assert seen["files"] == {"answer/response.txt": "pipeline.yml",
                             "answer/previous/response.txt": "deploy.sh v1",
                             "answer/previous/files/deploy.sh": "echo v1"}


LANDING = """<!DOCTYPE html><html lang="en"><head><meta name="viewport" content="width=device-width">
<style>:root{--muted:#aaaaaa} body{color:#222;background:#fff} .hero{width:1200px}
.btn{color:#fff;background:#4A86C5} .note{color:var(--muted);font-size:.8rem}
@media (min-width: 768px){.hero{width:1200px}} .faq-q:focus-visible{outline:2px solid #1F3F6E}</style></head>
<body><header>DoctoAnimo <a class="btn">Book</a></header><main><section id="faq"><h2>FAQ</h2>
<button class="faq-q" aria-expanded="false">Is it safe?</button><div class="faq-a">Yes.</div></section></main>
<footer><p class="note">2026</p></footer><script>document.getElementById('missing').addEventListener('click', () => {
document.querySelector('.faq-q').setAttribute('aria-expanded', 'true') })</script></body></html>"""


def test_landing_judged_in_one_direct_call_with_the_report_of_the_app(env, monkeypatch):
    """harness: app (eng-landing): no OpenCode; the app inspects the page and the judge reads its report, in one call."""
    async def no_harness(*a, **k):
        raise AssertionError("the landing page is no longer judged inside a harness")

    monkeypatch.setattr(J, "run_cli", no_harness)
    REPLY["text"] = json.dumps({"scores": {"responsive": 3, "accessibility": 2}, "issues": []})
    rid = env["run"](prompt="eng-landing", response="Here it is:\n" + LANDING)
    g = env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).json()
    assert g["mode"] == "api" and g["verdict"] == "fail" and len(CALLS) == 1 and g["tokens_in"] == 1000
    text = CALLS[0]["messages"][0]["content"]
    assert "Report of the app:" in text and "{{inspection}}" not in text and "You run inside" not in text
    assert "<button class=\"faq-q\"" in text  # the page itself is still sent: the judge reads the code
    assert ".btn: text #ffffff on #4a86c5 = 3.81:1" in text  # contrast measured (WCAG)
    assert "~12.8 px" in text and "  - missing" in text  # var() resolved for the small text; missing id
    assert ".hero: width 1200px" in text and "(min-width: 768px)" in text
    assert "ACCORDION LIKELY BROKEN" not in text
    # <summary> click flipping details.open by hand: the native toggle undoes it (found by a judge in Chromium)
    broken = LANDING.replace('<button class="faq-q" aria-expanded="false">Is it safe?</button><div class="faq-a">Yes.</div>',
                             '<details><summary>Is it safe?</summary>Yes.</details>').replace(
        "document.querySelector('.faq-q').setAttribute('aria-expanded', 'true')",
        "const d = document.querySelector('details'); d.open = !d.open")
    env["c"].post(f"/api/runs/{env['run'](prompt='eng-landing', response=broken)}/judge", json={"judge": "glm-5.3"})
    assert "ACCORDION LIKELY BROKEN" in CALLS[-1]["messages"][0]["content"]
    # a placeholder written in the page by a model is never replaced
    rid = env["run"](prompt="eng-landing", response=LANDING.replace("FAQ</h2>", "{{inspection}}</h2>"))
    env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"})
    assert "<h2>{{inspection}}</h2>" in CALLS[-1]["messages"][0]["content"]


def test_tailwind_page_compared_with_the_previous_page(env):
    db = env["db"]
    env["run"](prompt="eng-landing", response=LANDING)
    after = (LANDING.replace('<style>', '<script src="https://cdn.tailwindcss.com"></script><script>tailwind.config = '
                             '{theme:{extend:{colors:{primary:"#1F3F6E",accent:"#4A86C5"}}}}</script><style>')
             .replace('class="btn"', 'class="btn bg-accent md:px-4"').replace("Yes.", "Yes, always."))
    rid = env["run"](prompt="eng-tailwind", response=after)
    db.execute("UPDATE runs SET prompt_text=? WHERE id=?", ("Here is the landing page: " + LANDING, rid))
    REPLY["text"] = json.dumps({"scores": {"same_rendering": 4}, "issues": []})
    assert env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).status_code == 200
    text = CALLS[-1]["messages"][0]["content"]
    assert "Texts of the previous page missing or changed" in text and "  - Yes." in text
    assert "tailwind.config: found; declares #1F3F6E: yes, #4A86C5: yes" in text
    assert "Script (tailwind.config left aside): unchanged" in text and "Tailwind prefixes used: md" in text
    assert "@apply: none" in text and "same tags, headings and order" in text


def test_long_chained_task_cut():
    assert J.task_text("short") == "short"
    assert "task cut" in J.task_text("x" * (J.MAX_ANSWER_CHARS + 1))


def test_grades_shared_with_the_team_and_cleaned_when_read_back(env):
    """A judged campaign is shared with its grades (good ones only); a file from another PC is untrusted."""
    rid = env["run"]()
    assert env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).status_code == 200
    REPLY["text"] = "not json"
    env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "deepseek-v4.1-flash-1017"})  # failed grade: stays here
    shared = J.shared_judgments(env["db"], env["s"], rid)
    assert [g["judge"] for g in shared] == ["glm-5.3"] and shared[0]["verdict"] == "fail"
    assert {s["id"]: s["score"] for s in shared[0]["scores"]}["language_quality"] == 2
    assert "current" not in shared[0] and "error" not in shared[0]

    back = J.clean_shared_judgments(json.loads(json.dumps(shared)), J.criteria_version(env["s"]))
    assert back[0]["current"] and back[0]["scores"] == shared[0]["scores"] and back[0]["error"] is None
    evil = [{"verdict": "<script>", "scores": []}, "x",
            {"verdict": "pass", "judge": 5, "scores": [{"id": "a", "score": 9}, "x"], "issues": "no", "cost_usd": "1",
             "mode": "<b>", "criteria_version": "old"}]
    g, = J.clean_shared_judgments(evil, J.criteria_version(env["s"]))
    assert g["judge"] == "5" and g["scores"] == [{"id": "a", "label": "a", "score": None, "missing": False}] and g["issues"] == []
    assert g["cost_usd"] is None and g["mode"] == "api" and not g["current"]
    assert J.clean_shared_judgments("garbage", None) == []


def test_grading_an_answer_later_calls_the_reshare_hook(env):
    seen = []
    app = FastAPI()
    app.include_router(J.make_router(env["db"], env["s"], UsageCollector(), seen.append))
    rid = env["run"]()
    with TestClient(app) as c:
        assert c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).status_code == 200
        assert c.post(f"/api/runs/{env['run'](status='error')}/judge", json={"judge": "glm-5.3"}).status_code == 409
    assert seen == [1]  # only a successful grade triggers a new push


def test_scores_keyed_by_criterion_number_are_mapped_back():
    """DeepSeek sometimes answers {"1": 3, "2": 5...}: the numbers of the list in the judge prompt."""
    crit = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    p = J.parse_reply('{"scores": {"1": 4, "2": 5, "9": 1}, "issues": ["2: weak", "9: other"]}', crit)
    # criterion 3 got no score ("9" is not a criterion): not verified, so no pass (SAE-55)
    assert [x["score"] for x in p["scores"]] == [4, 5, None] and p["verdict"] == "partial"
    assert p["issues"][:2] == ["b: weak", "9: other"] and p["issues"][2].startswith("c: no valid score")
    p = J.parse_reply('{"scores": {"a": 2, "2": 5}}', crit)  # ids given: numbers ignored
    assert [x["score"] for x in p["scores"]] == [2, None, None]


def test_judge_has_its_own_timeout_and_retries_a_failed_connection(env, monkeypatch):
    """A refused connection (nothing sent, nothing paid) is tried once more; a timeout is not retried."""
    import httpx
    assert J.load_judges(env["s"])["timeout"] == 900  # not REQUEST_TIMEOUT (10 s in this test)
    real, tries = httpx.AsyncClient.stream, []

    def flaky(self, method, url, **kw):
        tries.append(url)
        if len(tries) == 1:
            raise httpx.ConnectError("certificate verify failed: Hostname mismatch")
        return real(self, method, url, **kw)

    monkeypatch.setattr(httpx.AsyncClient, "stream", flaky)
    # Only the judge's wait is removed: patching asyncio.sleep itself would also freeze the fake server's
    # event loop (same process, another thread), and the call would time out.
    monkeypatch.setattr(J, "RETRY_DELAY_S", 0)
    judge = J.get_judge(env["s"], "glm-5.3")
    text, t_in, t_out = asyncio.run(J.call_api(judge, "p", {"temperature": 0, "max_tokens": 10}, 5))
    assert len(tries) == 2 and "scores" in text and (t_in, t_out) == (1000, 200)

    def down(self, method, url, **kw):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(httpx.AsyncClient, "stream", down)
    with pytest.raises(J.JudgeError, match="tried 3 times"):
        asyncio.run(J.call_api(judge, "p", {"temperature": 0, "max_tokens": 10}, 5))


def test_judge_streamed_with_low_reasoning_and_errors_explained(env, monkeypatch):
    """Streamed call (Scaleway cuts long silent requests), reasoning_effort low for both judges, readable errors.
    A gateway error (refused before any answer, nothing paid) is tried 3 times."""
    monkeypatch.setattr(J, "RETRY_DELAY_S", 0)
    c, rid = env["c"], env["run"]()
    assert c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).status_code == 200
    assert CALLS[-1]["stream"] is True and CALLS[-1]["reasoning_effort"] == "low"
    REPLY.update(status=502, status_body="<h1>502 Bad Gateway</h1>")
    r = c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"})
    assert r.status_code == 502 and "HTTP 502 (tried 3 times)" in r.json()["detail"] and "Bad Gateway" in r.json()["detail"]
    CALLS.clear()
    REPLY.update(status=504, status_body="", status_times=2)  # seen 07/12/2026: two 504 in 2 s, then fine
    g = c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).json()
    assert len(CALLS) == 3 and g["verdict"] == "fail" and g["error"] is None
    REPLY.update(status=400, status_body="bad request", status_times=99)  # a refused request is never retried
    CALLS.clear()
    assert c.post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).status_code == 502 and len(CALLS) == 1
    REPLY.clear(); REPLY.update(text="", finish="length")
    rid2 = env["run"]()  # never graded: the failed grade is stored (a good grade is never erased)
    r = c.post(f"/api/runs/{rid2}/judge", json={"judge": "glm-5.3"})
    assert r.status_code == 502 and "ran out of max_tokens" in r.json()["detail"]
    g = env["db"].one("SELECT error, tokens_in, tokens_out, cost_usd FROM judgments WHERE run_id=? AND judge='glm-5.3'",
                      (rid2,))
    assert "ran out of max_tokens" in g["error"]
    assert (g["tokens_in"], g["tokens_out"]) == (1000, 200) and g["cost_usd"] > 0  # paid, even without a grade


def test_judge_phase_counted_in_campaign_progress_and_time_left(env):
    """The campaign is not over when its runs are: waiting -> grading -> done, with a time left that includes the judge."""
    s, db = env["s"], env["db"]
    m = CampaignManager(db, s, UsageCollector())
    cid = m.create("judged", ["good-model"], ["direct"], ["support-ticket", "ops-access"], 1, judge="glm-5.3")
    m.tasks[cid] = object()  # campaign running, runs not finished
    st = m.judge_status(cid)
    assert st["phase"] == "waiting" and st["total"] == 2 and st["done"] == 0
    assert st["eta_s"] is None and not st["mean_s"]  # never graded on this PC: unknown, not zero
    # two grades measured on this PC (20 s each): the 2 answers to grade take about 40 s
    for rid in (901, 902):
        db.execute("INSERT INTO judgments (run_id, judge, mode, created_at, verdict, scores_json, issues_json, latency_s)"
                   " VALUES (?, 'glm-5.3', 'api', '2026-12-01', 'pass', '[]', '[]', 20)", (rid,))
    assert m.judge_status(cid)["eta_s"] == 40
    # grading: 1 of 2 graded, the second one started 5 s ago
    m.judging[cid] = {"judge": "glm-5.3", "label": "GLM", "total": 2, "done": 1, "errors": 0, "current": 7,
                      "current_since": time.time() - 5, "modes": ["api", "api"]}
    st = m.judge_status(cid)
    assert st["phase"] == "grading" and (st["done"], st["total"]) == (1, 2) and 14 <= st["eta_s"] <= 15
    assert m.live_status(cid)["judging"]["phase"] == "grading"
    # over: counted from the grades kept in the database
    m.tasks.pop(cid), m.judging.pop(cid)
    rids = [r["id"] for r in db.query("SELECT id FROM runs WHERE campaign_id=?", (cid,))]
    db.execute("UPDATE runs SET status='success' WHERE campaign_id=?", (cid,))
    db.execute("INSERT INTO judgments (run_id, judge, mode, created_at, verdict, scores_json, issues_json)"
               " VALUES (?, 'glm-5.3', 'api', '2026-12-01', 'pass', '[]', '[]')", (rids[0],))
    st = m.judge_status(cid)
    assert st["phase"] == "done" and (st["done"], st["total"]) == (1, 2)
    # a campaign without a judge has no judge phase
    assert m.judge_status(m.create("plain", ["good-model"], ["direct"], ["support-ticket"], 1)) is None


def test_mean_grade_time_and_score():
    assert J.expected_grade_s({"api": 12.0}, "harness") == 12.0 and J.expected_grade_s({}, "api") is None
    assert J.grade_score({"scores": [{"score": 4}, {"score": 2}, {"score": None}]}) == 3.0
    assert J.grade_score({"scores": []}) is None


def test_failed_harness_grade_keeps_the_tokens_it_paid(env, monkeypatch):
    """A grade that fails after calling the model is paid all the same: its tokens, cost and calls are kept
    (seen 07/12/2026: eng-tailwind reached the step limit after 20 calls and showed $0)."""
    monkeypatch.setattr(J, "find_bin", lambda name: "/usr/local/bin/" + name)

    async def summary_instead_of_json(harness, model, context, prompt, s, run_key, collector, progress=None,
                                      extra_files=None):
        return RunResult("The maximum number of steps allowed for this agent has been reached.", 30.0, None,
                         90000, 4000, extra={"llm_calls": 2, "steps": [[40000, 2000], [50000, 2000]]})

    monkeypatch.setattr(J, "run_cli", summary_instead_of_json)
    rid = env["run"](prompt="fin-treasury", response="| Month | Cash |")
    assert env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "deepseek-v4.1-flash-1017"}).status_code == 502
    row = env["db"].one("SELECT * FROM judgments WHERE run_id=?", (rid,))
    assert row["verdict"] == "error" and "JSON" in row["error"]
    assert (row["tokens_in"], row["tokens_out"], row["llm_calls"]) == (90000, 4000, 2) and row["cost_usd"] > 0

    async def crashes_after_calls(harness, model, context, prompt, s, run_key, collector, progress=None,
                                  extra_files=None):
        e = RuntimeError("code de sortie 130")
        e.usage = {"in": 12000, "out": 300, "steps": [[12000, 300]]}  # set by run_cli on any failure
        raise e

    monkeypatch.setattr(J, "run_cli", crashes_after_calls)
    rid = env["run"](prompt="fin-treasury")
    assert env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "deepseek-v4.1-flash-1017"}).status_code == 502
    row = env["db"].one("SELECT * FROM judgments WHERE run_id=?", (rid,))
    assert "code de sortie 130" in row["error"] and (row["tokens_in"], row["llm_calls"]) == (12000, 1)
    assert row["cost_usd"] > 0


@pytest.mark.parametrize("err_chunk", [
    {"error": {"code": 502, "message": "provider went away"}},  # top-level error object only
    {"choices": [{"delta": {}, "finish_reason": "error"}]},     # finish_reason only
])
def test_judge_mid_stream_error_is_a_failed_grade_with_its_tokens(monkeypatch, err_chunk):
    """AC8: an error chunk after a 200 is a JudgeError (the text before it is not a grade), with the tokens billed."""
    import httpx
    chunks = [{"choices": [{"delta": {"content": '{"scores": {"x": 4}}'}}]}, err_chunk,
              {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3, "cost": 0.002}}]
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    real = httpx.AsyncClient
    monkeypatch.setattr(J.httpx, "AsyncClient", lambda **kw: real(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, text=body)), **kw))
    judge = {"id": "glm-5.3", "base_url": "http://fake/v1", "api_key": "k", "key_env": "SCW_SECRET_KEY"}
    with pytest.raises(J.JudgeError) as err:
        asyncio.run(J.call_api(judge, "p", {"temperature": 0, "max_tokens": 10}, 5))
    assert str(err.value).startswith("judge upstream error: ")
    assert (err.value.status, err.value.t_in, err.value.t_out) == (502, 10, 3)


SECRET = "orkey-" + "9f8e7d6c5b4a" * 4  # the value of OPENROUTER_API_KEY in these tests (no prefix rule matches it)


def _leaks(text: str, key: str = SECRET, n: int = 12) -> bool:
    return any(key[i:i + n] in (text or "") for i in range(len(key) - n + 1))


def test_judge_http_error_never_keeps_part_of_a_key(env, monkeypatch):
    """The judge's error body is scrubbed BEFORE its 300-character cut: a key cut in two is never kept, even partly."""
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    REPLY.update(status=400, status_body="a" * 280 + SECRET, status_times=99)
    rid = env["run"]()
    r = env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"})
    assert r.status_code == 502 and not _leaks(r.json()["detail"])
    g = env["db"].one("SELECT error FROM judgments WHERE run_id=?", (rid,))
    assert g["error"].startswith("judge error HTTP 400") and not _leaks(g["error"])


def test_stored_judge_error_is_scrubbed(env, monkeypatch):
    """Whatever the failure, the error written to judgments.error never holds a key (it is shared with the team)."""
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)

    async def boom(*a, **kw):
        raise J.JudgeError("x" * 980 + f" {SECRET} the judge printed a key")  # the 1000-character cut is in the key
    monkeypatch.setattr(J, "call_api", boom)
    rid = env["run"]()
    assert env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).status_code == 502
    g = env["db"].one("SELECT error FROM judgments WHERE run_id=?", (rid,))
    assert g["error"].startswith("xxx") and not _leaks(g["error"]) and len(g["error"]) <= 1000


def test_unparsable_judge_reply_is_scrubbed_before_its_cut(env, monkeypatch):
    """A reply that is not JSON is quoted in the error (first 200 characters): the key that straddles the cut is
    redacted on the whole reply first, so no piece of it is stored."""
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)

    async def reply(*a, **kw):
        return "a" * 190 + SECRET + " not json", 10, 5
    monkeypatch.setattr(J, "call_api", reply)
    rid = env["run"]()
    assert env["c"].post(f"/api/runs/{rid}/judge", json={"judge": "glm-5.3"}).status_code == 502
    g = env["db"].one("SELECT error FROM judgments WHERE run_id=?", (rid,))
    assert "Start of the reply: aaa" in g["error"] and not _leaks(g["error"])


def test_judge_issues_are_scrubbed_before_their_cut(monkeypatch):
    """Each issue of a judge's reply is cut to 500 characters, after its keys are redacted on the whole issue."""
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    crit = [{"id": "a"}]
    p = J.parse_reply(json.dumps({"scores": {"a": 4}, "issues": ["b" * 490 + SECRET]}), crit)
    assert p["issues"][0].startswith("bbb") and not _leaks(p["issues"][0]) and len(p["issues"][0]) <= 500


@pytest.mark.parametrize("base_url", ["https://openrouter.ai/api/v1", "https://OpenRouter.ai/api/v1/",
                                      "https://eu.openrouter.ai/api/v1", "https://openrouter.ai./api/v1"])
def test_judge_on_openrouter_is_refused_until_the_deferred_decision(monkeypatch, base_url):
    """Ruling "Judges on OpenRouter: deferred": such a judge is never called (it would run without the
    data_collection deny); it shows as unavailable with the reason."""
    def no_call(**kw):
        raise AssertionError("an OpenRouter judge must never be called")
    monkeypatch.setattr(J.httpx, "AsyncClient", no_call)
    judge = {"id": "vendor/judge", "base_url": base_url, "api_key": "k"}
    why = J.judge_ready(judge)
    assert why and "OpenRouter" in why and "deferred" in why
    with pytest.raises(J.JudgeError) as err:
        asyncio.run(J.call_api(judge, "p", {"temperature": 0, "max_tokens": 10}, 5))
    assert err.value.status == 409 and str(err.value) == why
    with pytest.raises(J.JudgeError) as err:
        asyncio.run(J.call_harness(judge, {"id": "h", "command": ["x"]}, "p", {}, None, UsageCollector(), "k"))
    assert err.value.status == 409
    assert J.judge_ready({**judge, "base_url": "https://notopenrouter.ai/v1"}) is None
