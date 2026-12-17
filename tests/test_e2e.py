"""Test de bout en bout avec un faux serveur de modèles (API compatible OpenAI)."""
import asyncio
import csv
import io
import json
import socket
import threading
import time

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient

fake = FastAPI()


@fake.post("/api/chat")
async def ollama_chat(req: Request):
    body = await req.json()
    if not body.get("stream"):  # appel à blanc
        return {"message": {"content": "k"}, "done": True}
    seed = body["options"]["seed"]
    answer = f"seed={seed} ctx={body['options']['num_ctx']} th={body['options'].get('num_thread')} Hello Dr Martin, refund within 5 to 10 business days. The DoctoAnimo Support Team"

    async def gen():
        if body["options"]["num_ctx"] == 777:  # réponse très lente (test du bouton Arrêter)
            for _ in range(200):
                await asyncio.sleep(0.1)
                yield json.dumps({"message": {"content": "x"}, "done": False}) + "\n"
        yield json.dumps({"message": {"content": answer[:6]}, "done": False}) + "\n"
        yield json.dumps({"message": {"content": answer[6:]}, "done": False}) + "\n"
        yield json.dumps({"message": {"content": ""}, "done": True, "done_reason": "stop",
                          "prompt_eval_count": 100, "eval_count": 50, "eval_duration": 2_000_000_000}) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


CREATED: list[dict] = []


@fake.post("/api/create")
async def ollama_create(req: Request):
    CREATED.append(await req.json())
    return {"status": "success"}


DEFAULT_TAGS = [{"name": "native-model:latest"}]
TAGS = {"models": list(DEFAULT_TAGS)}  # modèles « installés » dans le faux Ollama


@fake.get("/api/tags")
async def ollama_tags():
    return TAGS


DELETED: list[str] = []


@fake.api_route("/api/delete", methods=["DELETE"])
async def ollama_delete(req: Request):
    body = await req.json()
    name = body.get("model") or body.get("name")
    DELETED.append(name)
    TAGS["models"] = [m for m in TAGS["models"] if m["name"] != name]
    return {}


@fake.get("/api/ps")
async def ollama_ps():
    return {"models": [{"name": "native-model", "model": "native-model", "size": 4_000_000_000, "size_vram": 3_000_000_000}]}


@fake.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    user = body["messages"][-1]["content"]
    if any(isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"])
           for m in body["messages"]):  # like Scaleway glm-5.3: a text-only model refuses the whole call
        return JSONResponse({"error": {"code": 400, "message": "not a multimodal model"}}, status_code=400)
    if (body.get("max_tokens") or 0) > 1000:  # like Scaleway: a longer reply than the model's limit is refused
        return JSONResponse({"error": {"code": 400, "message": "max_completion_tokens is limited to 1000"}}, status_code=400)
    if "email subject" in user and body["model"] == "bad-model":
        return JSONResponse({"error": "boom"}, status_code=500)  # erreur simulée sur un seul modèle
    if "email subject" in user:
        answer = '["Objet un", "Objet deux", "Objet trois"]'
    elif "Dr Martin" in user:
        answer = "Hello Dr Martin, refund within 5 to 10 business days. The DoctoAnimo Support Team"
    elif "Tailwind" in user:  # chained prompt: echoes the previous answer it received
        answer = "MIGRATED<<" + user.split("previous step:\n", 1)[-1].split("\nMigrate", 1)[0] + ">>"
    elif "landing page" in user:
        answer = "<html>landing v1</html>"
    elif "couper-ici" in user:
        answer = "début coupé"
    else:
        answer = "texte"

    async def gen():
        for piece in (answer[:5], answer[5:]):
            yield "data: " + json.dumps({"choices": [{"delta": {"content": piece}}]}) + "\n\n"
        if "couper-ici" in user:  # fenêtre de contexte pleine, comme Ollama
            yield "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "length"}]}) + "\n\n"
        yield "data: " + json.dumps({"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 7}}) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    import os, shutil
    import sys
    from pathlib import Path

    # app.state reads DATA_DIR, CONFIG_DIR… once, at its first import: loaded before this fixture, it would ignore them
    assert "app.state" not in sys.modules, "app.state was imported before the e2e fixture: import it inside the test"

    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(fake, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)

    root = Path(__file__).resolve().parent.parent
    cfg = tmp_path_factory.mktemp("cfg")
    shutil.copy(root / "config" / "harnesses.yaml", cfg)
    with open(cfg / "harnesses.yaml", "a", encoding="utf-8") as f:  # faux agent qui écrit son livrable dans un fichier
        f.write(f"  - {{id: fake-agent, label: Faux agent, type: cli, "
                f"command: [{json.dumps(sys.executable)}, {json.dumps(str(root / 'tests' / 'fake_agent.py'))}, '{{prompt}}']}}\n")
        # même agent, mais sans texte final dans sa sortie JSON (livrable seulement dans index.html)
        f.write(f"  - {{id: fake-agent-silent, label: Faux agent muet, type: cli, output: opencode-json, "
                f"env: {{FAKE_AGENT_SILENT: '1'}}, "
                f"command: [{json.dumps(sys.executable)}, {json.dumps(str(root / 'tests' / 'fake_agent.py'))}, '{{prompt}}']}}\n")
    (cfg / "models.yaml").write_text(
        "models:\n"
        f"  - {{id: good-model, base_url: 'http://127.0.0.1:{port}/v1', api_key: x, price_in_per_mtok: 1, price_out_per_mtok: 2}}\n"
        f"  - {{id: native-model, api: ollama, ollama_url: 'http://127.0.0.1:{port}', num_ctx: 4096, base_url: 'http://127.0.0.1:{port}/v1'}}\n"
        f"  - {{id: bad-model, base_url: 'http://127.0.0.1:{port}/v1', api_key: x}}\n")
    old_config = os.environ.get("CONFIG_DIR")
    os.environ.update(DATA_DIR=str(tmp_path_factory.mktemp("data")), CONFIG_DIR=str(cfg),
                      PROMPTS_DIR=str(root / "prompts"), RETRIES="1", REQUEST_TIMEOUT="10",
                      AUTO_SHARE="0",  # jamais de push vers GitHub pendant les tests
                      ALLOWED_HOSTS="testserver")  # nom d'hôte du client de test
    from app.main import app
    with TestClient(app) as c:
        yield c
    server.should_exit = True
    # Test modules run after this one read the real config (tests/test_cloud_models.py reads the real catalog).
    if old_config is None:
        os.environ.pop("CONFIG_DIR", None)
    else:
        os.environ["CONFIG_DIR"] = old_config


def wait_done(client, cid, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        c = client.get(f"/api/campaigns/{cid}").json()
        if c["status"] != "running":
            return c
        time.sleep(0.2)
    raise AssertionError("campagne non terminée")


def test_campaign_end_to_end_with_error_isolation(client):
    cat = client.get("/api/catalog").json()
    assert {m["id"] for m in cat["models"]} == {"good-model", "bad-model", "native-model"}

    r = client.post("/api/campaigns", json={
        "name": "e2e", "models": ["good-model", "bad-model"], "harnesses": ["direct"],
        "prompts": ["mkt-email-subjects", "support-ticket"], "repetitions": 2})
    assert r.status_code == 200
    camp = wait_done(client, r.json()["id"])
    assert camp["status"] == "done" and camp["total"] == 8
    # l'erreur de bad-model sur 1 prompt ne bloque pas le reste
    assert camp["counts"] == {"success": 6, "error": 2}

    runs = client.get("/api/runs", params={"campaign_id": camp["id"]}).json()
    good = [x for x in runs if x["model"] == "good-model"]
    assert all(x["status"] == "success" and x["tokens_in"] == 11 and x["tokens_out"] == 7 and x["passed"] == 1
               and x["latency_s"] > 0 and x["ttft_s"] is not None for x in good)
    assert all(x["tokens_estimated"] == 0 for x in good)
    bad = [x for x in runs if x["status"] == "error"]
    assert len(bad) == 2 and all(x["attempts"] == 2 for x in bad)  # 1 essai + 1 retry

    detail = client.get(f"/api/runs/{good[0]['id']}").json()
    assert detail["response"] and detail["checks"]
    assert detail["cost_usd"] == pytest.approx((11 * 1 + 7 * 2) / 1e6)
    err = client.get(f"/api/runs/{bad[0]['id']}").json()
    assert "HTTP 500" in err["error"]


def test_exports_and_filters(client):
    csv_text = client.get("/api/export.csv", params={"model": "good-model"}).content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert rows and all(r["model"] == "good-model" for r in rows)
    assert {"latency_s", "tokens_in", "tokens_out", "tokens_total", "status", "response"} <= set(rows[0])
    assert rows[0]["tokens_total"] == "18"

    data = client.get("/api/export.json", params={"domain": "support"}).json()
    assert data["runs"] and all(r["domain"] == "support" for r in data["runs"])

    agg = client.get("/api/aggregates").json()
    g = next(a for a in agg if a["model"] == "good-model")
    assert g["latency_s"]["n"] > 0 and g["tokens_out"]["mean"] == 7


def test_same_config_same_prompts_version(client):
    body = {"models": ["good-model"], "harnesses": ["direct"], "prompts": ["support-ticket"], "repetitions": 1}
    a = wait_done(client, client.post("/api/campaigns", json=body).json()["id"])
    b = wait_done(client, client.post("/api/campaigns", json=body).json()["id"])
    assert a["prompts_version"] == b["prompts_version"] and a["config"] == b["config"]


def test_validation_errors(client):
    r = client.post("/api/campaigns", json={"models": ["nope"], "harnesses": ["direct"], "repetitions": 1})
    assert r.status_code == 400
    r = client.post("/api/campaigns", json={"models": [], "harnesses": ["direct"], "repetitions": 1})
    assert r.status_code == 400


# Ces tests supposent OpenCode ABSENT (cas du conteneur) ; sur une machine où il est installé, on les saute.
needs_no_opencode = pytest.mark.skipif(__import__("shutil").which("opencode") is not None,
                                       reason="OpenCode est installé sur cette machine")


@needs_no_opencode
def test_cli_harness_missing_command_is_isolated_error(client):
    r = client.post("/api/campaigns", json={"models": ["good-model"], "harnesses": ["opencode", "direct"],
                                            "prompts": ["support-ticket"], "repetitions": 1})
    camp = wait_done(client, r.json()["id"])
    runs = client.get("/api/runs", params={"campaign_id": camp["id"]}).json()
    by_h = {x["harness"]: x for x in runs}
    assert by_h["direct"]["status"] == "success"
    assert by_h["opencode"]["status"] == "error"


def test_index_served(client):
    assert "Soleur Bench" in client.get("/").text


def test_ollama_native_backend_metrics(client):
    r = client.post("/api/campaigns", json={"models": ["native-model"], "harnesses": ["direct"],
                                            "prompts": ["support-ticket"], "repetitions": 2})
    camp = wait_done(client, r.json()["id"])
    assert camp["counts"] == {"success": 2}
    runs = client.get("/api/runs", params={"campaign_id": camp["id"]}).json()
    for x in runs:
        assert x["tokens_in"] == 100 and x["tokens_out"] == 50 and x["tokens_estimated"] == 0
        assert x["tokens_per_s"] == 25.0 and x["finish_reason"] == "stop"
        assert x["vram_mb"] == 2861 and x["gpu_pct"] == 75
        assert x["passed"] == 1
    # graine = numéro de répétition (reproductibilité, comme benchmark.py)
    texts = {x["repetition"]: client.get(f"/api/runs/{x['id']}").json()["response"] for x in runs}
    assert texts[1].startswith("seed=1 ctx=4096") and texts[2].startswith("seed=2")


@needs_no_opencode
def test_unavailable_harness_flagged_and_not_retried(client):
    h = {x["id"]: x for x in client.get("/api/catalog").json()["harnesses"]}
    assert h["direct"]["available"] is True and h["opencode"]["available"] is False
    r = client.post("/api/campaigns", json={"models": ["good-model"], "harnesses": ["opencode"],
                                            "prompts": ["support-ticket"], "repetitions": 1})
    camp = wait_done(client, r.json()["id"])
    (run,) = client.get("/api/runs", params={"campaign_id": camp["id"]}).json()
    assert run["status"] == "error" and run["attempts"] == 1


def test_campaign_context_window_override(client):
    """La fenêtre choisie pour la campagne remplace celle de models.yaml et est enregistrée sur chaque run."""
    cat = client.get("/api/catalog").json()
    assert next(m for m in cat["models"] if m["id"] == "native-model")["num_ctx"] == 4096
    r = client.post("/api/campaigns", json={"models": ["native-model", "good-model"], "harnesses": ["direct"],
                                            "prompts": ["support-ticket"], "repetitions": 1, "num_ctx": 16384})
    camp = wait_done(client, r.json()["id"])
    assert camp["config"]["num_ctx"] == 16384
    runs = {x["model"]: x for x in client.get("/api/runs", params={"campaign_id": camp["id"]}).json()}
    assert runs["native-model"]["num_ctx"] == 16384
    assert runs["good-model"]["num_ctx"] is None  # API OpenAI : non réglable
    assert client.get(f"/api/runs/{runs['native-model']['id']}").json()["response"].startswith("seed=1 ctx=16384")
    csv_text = client.get("/api/export.csv", params={"campaign_id": camp["id"]}).content.decode("utf-8-sig")
    assert "num_ctx" in csv_text.splitlines()[0]


def test_campaign_context_window_default_and_bounds(client):
    r = client.post("/api/campaigns", json={"models": ["native-model"], "harnesses": ["direct"],
                                            "prompts": ["support-ticket"], "repetitions": 1})
    camp = wait_done(client, r.json()["id"])
    (run,) = client.get("/api/runs", params={"campaign_id": camp["id"]}).json()
    assert camp["config"]["num_ctx"] is None and run["num_ctx"] == 4096
    for bad in (100, 2_000_000):
        assert client.post("/api/campaigns", json={"models": ["native-model"], "harnesses": ["direct"],
                                                   "repetitions": 1, "num_ctx": bad}).status_code == 422


def test_harness_uses_derived_context_model(client):
    """Pour les harnais (API OpenAI d'Ollama, qui ignore num_ctx), un modèle dérivé est créé une fois."""
    import asyncio
    from app.config import load_models
    from app.runner import ensure_ctx_model
    native = next(m for m in load_models() if m["id"] == "native-model")
    up = asyncio.run(ensure_ctx_model({**native, "num_ctx": 32768}, 10))
    assert up["id"] == "native-model-ctx32768"
    asyncio.run(ensure_ctx_model({**native, "num_ctx": 32768}, 10))
    made = [c for c in CREATED if c["model"] == "native-model-ctx32768"]
    assert len(made) == 1 and made[0]["from"] == "native-model" and made[0]["parameters"] == {"num_ctx": 32768}
    other = next(m for m in load_models() if m["id"] == "good-model")
    assert asyncio.run(ensure_ctx_model(other, 10)) is other  # pas Ollama : inchangé


def test_benchmark_endpoint(client):
    b = client.get("/api/benchmark").json()
    assert b["version"] == client.get("/api/catalog").json()["prompts_version"]
    assert "DoctoAnimo" in b["context"] and len(b["prompts"]) == 44
    sup = next(x for x in b["prompts"] if x["id"] == "support-ticket")
    assert "Dr Martin" in sup["prompt"] and {"max_words": 150} in sup["checks"]
    assert {"min_bullets": 6} in next(x for x in b["prompts"] if x["id"] == "legal-rgpd")["checks"]
    # Every prompt has a department and a prompting technique; a chained prompt points to an earlier prompt
    # of the same department and contains the placeholder filled at run time.
    ids = [x["id"] for x in b["prompts"]]
    assert len(set(ids)) == len(ids)
    for x in b["prompts"]:
        assert x["technique"] and x["domain"] in {"engineering", "marketing", "legal", "finance", "operations",
                                                   "product", "sales", "support"}, x["id"]
        assert ("{{previous_output}}" in x["prompt"]) == bool(x["depends_on"]), x["id"]
        if x["depends_on"]:
            parent = next(p for p in b["prompts"] if p["id"] == x["depends_on"])
            assert ids.index(parent["id"]) < ids.index(x["id"]) and parent["domain"] == x["domain"]
    assert {x["id"] for x in b["prompts"] if x["depends_on"]} == {
        "eng-tailwind", "mkt-flyer", "legal-terms", "ops-cicd",
        "eng-landing-chain-2", "eng-landing-chain-3", "eng-sql-chain-2", "eng-sql-chain-3"}
    # every benchmark prompt has a stored judge prompt with many criteria and the run-time placeholders
    for x in b["prompts"]:
        assert len(x["judge_criteria"]) >= 6, x["id"]
        assert all(ph in x["judge_prompt"] for ph in ("{{company_context}}", "{{prompt}}", "{{response}}"))
        assert "{{tools}}" not in x["judge_prompt"] and x["judge_harness"] in ("required", "optional", "none", "app")
        assert (x["judge_harness"] == "none") == ("No tools needed" in x["judge_prompt"])
        assert "{{criteria}}" not in x["judge_prompt"] and x["judge_criteria"][0]["id"] in x["judge_prompt"]


def test_chained_prompt_gets_previous_answer(client):
    """A chained prompt (depends_on) adds its previous prompt to the campaign, runs after it, and receives the answer
    of the same model + harness + repetition in place of {{previous_output}}; the judge sees that filled prompt."""
    r = client.post("/api/campaigns", json={"models": ["good-model"], "harnesses": ["direct"],
                                            "prompts": ["eng-tailwind"], "repetitions": 2})
    camp = wait_done(client, r.json()["id"])
    assert camp["config"]["prompts"] == ["eng-landing", "eng-tailwind"]  # parent added, in benchmark order
    runs = client.get("/api/runs", params={"campaign_id": camp["id"]}).json()
    assert len(runs) == 4 and all(x["status"] == "success" for x in runs)
    child = client.get(f"/api/runs/{next(x['id'] for x in runs if x['prompt_id'] == 'eng-tailwind')}").json()
    assert child["response"] == "MIGRATED<<<html>landing v1</html>>>"
    assert "{{previous_output}}" not in child["prompt_text"] and "<html>landing v1</html>" in child["prompt_text"]


def test_chained_prompt_without_previous_answer_fails_cleanly():
    from app.campaigns import chain_output, with_chain_parents
    prompts = [{"id": "a"}, {"id": "b", "depends_on": "a"}, {"id": "c", "depends_on": "b"}, {"id": "d"}]
    assert with_chain_parents(["c", "d"], prompts) == ["a", "b", "c", "d"]
    with pytest.raises(ValueError):
        with_chain_parents(["x"], [{"id": "x", "depends_on": "gone"}])
    assert chain_output(None) is None and chain_output({"status": "error", "response": "x"}) is None
    assert chain_output({"status": "success", "response": "  "}) is None
    files = json.dumps({"files": {"index.html": "<html>ok</html>"}})
    assert chain_output({"status": "success", "response": "Done.", "files_json": files}) == \
        "Done.\n\n--- file: index.html ---\n<html>ok</html>"


def test_progress_phases_reported(client):
    """Le runner Ollama signale ses étapes et le nombre de tokens générés (suivi en direct)."""
    import asyncio
    from app.config import get_settings, load_models
    from app.runner import run_ollama
    native = next(m for m in load_models() if m["id"] == "native-model")
    seen = []
    asyncio.run(run_ollama(native, "ctx", "prompt", get_settings(), seed=1, progress=lambda **u: seen.append(u)))
    phases = [u["phase"] for u in seen]
    assert phases[:2] == ["load", "prompt"] and phases[-1] == "gen"
    assert [u["tokens"] for u in seen if u["phase"] == "gen"] == [1, 2]


def test_live_endpoint_and_num_thread(client):
    r = client.post("/api/campaigns", json={"models": ["native-model"], "harnesses": ["direct"],
                                            "prompts": ["support-ticket"], "repetitions": 2, "num_thread": 10})
    cid = r.json()["id"]
    assert client.get(f"/api/campaigns/{cid}/live").status_code == 200
    camp = wait_done(client, cid)
    assert camp["config"]["num_thread"] == 10
    live = client.get(f"/api/campaigns/{cid}/live").json()
    assert live["running"] == [] and live["pending"] == 0 and live["eta_s"] == 0 and live["mean_run_s"] is not None
    run = client.get("/api/runs", params={"campaign_id": cid}).json()[0]
    assert "th=10" in client.get(f"/api/runs/{run['id']}").json()["response"]
    assert client.get("/api/campaigns/999999/live").status_code == 404
    assert client.post("/api/campaigns", json={"models": ["native-model"], "harnesses": ["direct"],
                                               "repetitions": 1, "num_thread": 0}).status_code == 422


def test_derived_model_includes_threads(client):
    import asyncio
    from app.config import load_models
    from app.runner import ensure_ctx_model
    native = next(m for m in load_models() if m["id"] == "native-model")
    up = asyncio.run(ensure_ctx_model({**native, "num_ctx": 8192, "num_thread": 10}, 10))
    assert up["id"] == "native-model-ctx8192-t10"
    made = next(c for c in CREATED if c["model"] == "native-model-ctx8192-t10")
    assert made["parameters"] == {"num_ctx": 8192, "num_thread": 10}


def test_models_discovered_from_ollama(client):
    """Les modèles installés dans Ollama mais absents de models.yaml sont proposés (décochés), sans les dérivés."""
    from app import config
    TAGS["models"] = [{"name": "native-model:latest"}, {"name": "extra-model:3b"},
                      {"name": "native-model-ctx32768"}, {"name": "native-model-ctx8192-t10"}]
    config._cache.clear()
    try:
        cat = client.get("/api/catalog").json()
        ids = [m["id"] for m in cat["models"]]
        assert ids[:3] == ["good-model", "native-model", "bad-model"]  # ceux du benchmark d'abord
        assert ids[3:] == ["extra-model:3b"]  # le modèle de config et les dérivés ne sont pas dupliqués
        extra = cat["models"][3]
        assert extra["discovered"] is True and extra["num_ctx"] == 4096 and extra["label"] == "extra-model:3b"  # nom lisible, sans suffixe (intertitre dans l’interface)
        assert all(m["discovered"] is False for m in cat["models"][:3])
        # un modèle détecté se lance comme les autres (API native Ollama)
        r = client.post("/api/campaigns", json={"models": ["extra-model:3b"], "harnesses": ["direct"],
                                                "prompts": ["support-ticket"], "repetitions": 1})
        assert r.status_code == 200
        camp = wait_done(client, r.json()["id"])
        assert camp["counts"] == {"success": 1}
    finally:
        TAGS["models"] = list(DEFAULT_TAGS)
        config._cache.clear()


def test_discovery_can_be_disabled_and_survives_ollama_down(client, monkeypatch):
    from app import config
    monkeypatch.setenv("DISCOVER_OLLAMA_MODELS", "0")
    TAGS["models"] = [{"name": "extra-model:3b"}]
    config._cache.clear()
    try:
        assert [m["id"] for m in config.load_models()] == ["good-model", "native-model", "bad-model"]
    finally:
        TAGS["models"] = list(DEFAULT_TAGS)
        config._cache.clear()
    # Ollama injoignable : pas d'erreur, aucun modèle détecté
    assert config.discover_ollama_models([{"id": "x", "api": "ollama", "ollama_url": "http://127.0.0.1:9"}]) == []


def test_benchmark_model_not_installed_is_flagged_and_refused(client):
    from app import config
    TAGS["models"] = []  # Ollama répond, mais native-model n'est pas téléchargé
    config._cache.clear()
    try:
        m = {x["id"]: x for x in client.get("/api/catalog").json()["models"]}
        assert m["native-model"]["installed"] is False
        assert m["good-model"]["installed"] is None  # API OpenAI : non vérifiable
        r = client.post("/api/campaigns", json={"models": ["native-model"], "harnesses": ["direct"],
                                                "prompts": ["support-ticket"], "repetitions": 1})
        assert r.status_code == 400 and "non installé" in r.json()["detail"] and "native-model" in r.json()["detail"]
    finally:
        TAGS["models"] = list(DEFAULT_TAGS)
        config._cache.clear()
    assert {x["id"]: x for x in client.get("/api/catalog").json()["models"]}["native-model"]["installed"] is True
    # Ollama injoignable : statut inconnu (None), pas de refus
    assert config.is_installed({"id": "x", "api": "ollama", "ollama_url": "http://127.0.0.1:9"}) is None


def test_durations_history_and_expected(client):
    r = client.post("/api/campaigns", json={"models": ["native-model"], "harnesses": ["direct"],
                                            "prompts": ["support-ticket"], "repetitions": 2})
    wait_done(client, r.json()["id"])
    d = client.get("/api/durations").json()
    row = next(x for x in d if (x["model"], x["harness"], x["prompt_id"]) == ("native-model", "direct", "support-ticket"))
    assert row["n"] >= 2 and row["mean_s"] >= 0
    from app.campaigns import CampaignManager
    hist = [{"model": "m", "harness": "h", "prompt_id": "a", "n": 2, "mean_s": 10.0},
            {"model": "m", "harness": "h", "prompt_id": "b", "n": 1, "mean_s": 40.0}]
    assert CampaignManager.expected(hist, "m", "h", "a") == (10.0, 2)   # même prompt
    assert CampaignManager.expected(hist, "m", "h", "c") == (20.0, 3)   # repli : moyenne pondérée du modèle × harnais
    assert CampaignManager.expected(hist, "x", "h", "a") == (None, 0)


def test_models_tab_sizes_roles_and_delete(client):
    from app import config
    TAGS["models"] = [{"name": "native-model:latest", "size": 6_000_000_000, "details": {"parameter_size": "8B", "quantization_level": "Q4_K_M"}},
                      {"name": "extra-model:3b", "size": 2_000_000_000, "details": {"parameter_size": "3B"}},
                      {"name": "native-model-ctx32768", "size": 6_000_000_000, "details": {}}]
    config.clear_ollama_cache()
    try:
        o = client.get("/api/ollama/models").json()
        assert o["reachable"] is True and o["missing_benchmark"] == []
        roles = {m["name"]: m["role"] for m in o["models"]}
        assert roles == {"native-model:latest": "benchmark", "extra-model:3b": "other", "native-model-ctx32768": "derived"}
        assert next(m for m in o["models"] if m["name"] == "extra-model:3b")["size_bytes"] == 2_000_000_000
        cat = {m["id"]: m for m in client.get("/api/catalog").json()["models"]}
        assert cat["native-model"]["size_bytes"] == 6_000_000_000 and cat["native-model"]["parameter_size"] == "8B"
        assert cat["extra-model:3b"]["size_bytes"] == 2_000_000_000
        assert cat["good-model"]["size_bytes"] is None  # API OpenAI : pas de taille
        # suppression
        r = client.post("/api/ollama/models/delete", json={"name": "extra-model:3b"})
        assert r.status_code == 200 and DELETED[-1] == "extra-model:3b"
        assert "extra-model:3b" not in {m["name"] for m in client.get("/api/ollama/models").json()["models"]}
        assert client.post("/api/ollama/models/delete", json={"name": "nope:1b"}).status_code == 404
    finally:
        TAGS["models"] = list(DEFAULT_TAGS)
        config.clear_ollama_cache()


def test_delete_refused_while_campaign_runs(client):
    from app.state import manager
    manager.tasks[-1] = object()  # simule une campagne en cours
    try:
        r = client.post("/api/ollama/models/delete", json={"name": "native-model:latest"})
        assert r.status_code == 409 and "campagne" in r.json()["detail"]
    finally:
        manager.tasks.pop(-1, None)


def test_cancel_interrupts_running_run(client):
    """« Arrêter » interrompt aussi le run en cours (réponse de 20 s) au lieu d'attendre sa fin."""
    r = client.post("/api/campaigns", json={"models": ["native-model"], "harnesses": ["direct"],
                                            "prompts": ["support-ticket"], "repetitions": 3, "num_ctx": 777})
    cid = r.json()["id"]
    end = time.time() + 10
    while time.time() < end and not client.get(f"/api/campaigns/{cid}/live").json()["running"]:
        time.sleep(0.1)
    assert client.get(f"/api/campaigns/{cid}/live").json()["running"], "le run n'a pas démarré"
    t0 = time.time()
    assert client.post(f"/api/campaigns/{cid}/cancel").status_code == 200
    camp = wait_done(client, cid, timeout=5)
    assert time.time() - t0 < 5  # sans le correctif : ~20 s par run
    assert camp["status"] == "cancelled" and camp["counts"] == {"cancelled": 3}
    runs = client.get("/api/runs", params={"campaign_id": cid}).json()
    assert all(x["status"] == "cancelled" for x in runs)
    assert any(x["error"] == "arrêté par l'utilisateur" for x in runs)


def test_cpu_pct_in_export(client):
    """Part du modèle sur le processeur = 100 − part sur le GPU (cpu_share_pct) ; cpu_pct = charge mesurée du processeur."""
    r = client.post("/api/campaigns", json={"models": ["native-model"], "harnesses": ["direct"],
                                            "prompts": ["support-ticket"], "repetitions": 1})
    cid = wait_done(client, r.json()["id"])["id"]
    rows = list(csv.DictReader(io.StringIO(client.get("/api/export.csv", params={"campaign_id": cid}).content.decode("utf-8-sig"))))
    assert rows[0]["gpu_pct"] == "75" and rows[0]["cpu_share_pct"] == "25"
    assert "gpu_util_pct" in rows[0] and "llm_calls" in rows[0] and "ram_model_mb" in rows[0]


def test_campaign_responses_and_delete(client):
    r = client.post("/api/campaigns", json={"name": "à supprimer", "models": ["good-model"], "harnesses": ["direct"],
                                            "prompts": ["support-ticket", "mkt-email-subjects"], "repetitions": 2})
    cid = wait_done(client, r.json()["id"])["id"]
    rs = client.get(f"/api/campaigns/{cid}/responses").json()
    assert len(rs) == 4 and [x["prompt_id"] for x in rs] == ["mkt-email-subjects"] * 2 + ["support-ticket"] * 2
    assert all(x["response"] and isinstance(x["checks"], list) for x in rs)
    assert client.get("/api/campaigns/999999/responses").status_code == 404
    # suppression : la campagne et ses runs disparaissent
    assert client.delete(f"/api/campaigns/{cid}").status_code == 200
    assert client.get(f"/api/campaigns/{cid}").status_code == 404
    assert client.get("/api/runs", params={"campaign_id": cid}).json() == []
    assert client.delete(f"/api/campaigns/{cid}").status_code == 404


def test_delete_running_campaign_refused(client):
    from app.state import manager
    r = client.post("/api/campaigns", json={"models": ["good-model"], "harnesses": ["direct"],
                                            "prompts": ["support-ticket"], "repetitions": 1})
    cid = wait_done(client, r.json()["id"])["id"]
    manager.tasks[cid] = object()  # simule « en cours »
    try:
        assert client.delete(f"/api/campaigns/{cid}").status_code == 409
    finally:
        manager.tasks.pop(cid, None)


def test_share_all_disabled_in_tests(client):
    # AUTO_SHARE=0 dans les tests : le bouton « tout partager » refuse proprement, sans toucher à git.
    r = client.post("/api/team/share-all")
    assert r.status_code == 400 and "disabled" in r.json()["detail"]


def test_health_reports_versions(client):
    h = client.get("/api/health").json()
    assert h["version"] and h["version"] == h["disk_version"]


def test_unknown_method_is_405(client):
    # Ce qu'un serveur trop ancien renvoie pour une action récente : l'interface le traduit en conseil de redémarrage.
    assert client.put("/api/campaigns/1").status_code == 405


def test_compare_view(client):
    r = client.post("/api/campaigns", json={"models": ["good-model"], "harnesses": ["direct"],
                                            "prompts": ["eng-landing"], "repetitions": 2})
    wait_done(client, r.json()["id"])
    d = client.get("/api/compare").json()
    assert d["group"] and d["groups"][0]["runs"] >= 2
    agg = [a for a in d["aggregates"] if a["model"] == "good-model"]
    assert agg and agg[0]["success"] >= 2 and agg[0]["machine"]  # machine relevée au lancement
    resp = client.get("/api/compare/responses", params={"prompt_id": "eng-landing", "group": d["group"]}).json()
    assert any(x["model"] == "good-model" and x["response"] for x in resp)


def test_summary_duel_and_detail(client):
    """Synthèse : une ligne par config (modèle × harnais × machine), conformité par domaine, médiane et étendue des
    durées ; puis tous les essais d'une config (vues Duel et Détail)."""
    r = client.post("/api/campaigns", json={"models": ["good-model"], "harnesses": ["direct"],
                                            "prompts": ["eng-landing"], "repetitions": 2})
    wait_done(client, r.json()["id"])
    d = client.get("/api/summary").json()
    assert d["pc"] and d["pc"] != "*"  # machine choisie par défaut : jamais toutes mélangées
    row = next(x for x in d["rows"] if x["model"] == "good-model" and x["harness"] == "direct")
    assert row["runs"] >= 2 and row["latency_s"]["min"] <= row["latency_s"]["median"] <= row["latency_s"]["max"]
    eng = row["domains"]["engineering"]
    assert eng["runs"] >= 2 and eng["checked"] == eng["runs"] and row["prompts_total"] >= row["prompts"] >= 1
    assert row["reviews"] == {"ok": 0, "ko": 0, "doute": 0}
    assert client.get("/api/summary", params={"pc": "*", "domain": "legal"}).json()["rows"] == []
    runs = client.get("/api/config-runs", params={"key": row["key"], "group": d["group"]}).json()
    assert len(runs) == row["runs"] and all(x["response"] for x in runs)


def test_failures_classified_shown_and_retried(client):
    """Un essai en échec apparaît dans la synthèse avec sa cause, et « Relancer » le refait dans la même campagne."""
    r = client.post("/api/campaigns", json={"models": ["bad-model"], "harnesses": ["direct"],
                                            "prompts": ["mkt-email-subjects", "support-ticket"], "repetitions": 1})
    cid = r.json()["id"]
    assert wait_done(client, cid)["counts"] == {"success": 1, "error": 1}
    d = client.get("/api/summary", params={"pc": "*"}).json()
    row = next(x for x in d["rows"] if x["model"] == "bad-model")
    assert row["failed"] >= 1 and row["causes"] == {"server": row["failed"]}  # HTTP 500 du faux serveur
    f = next(x for x in d["failures"] if x["model"] == "bad-model")
    assert f["cause_label"] and f["todo"] and "HTTP" in f["error"] and f["key"] == row["key"]
    assert client.post(f"/api/campaigns/{cid}/retry").json() == {"ok": True, "retried": 1}
    camp = wait_done(client, cid)
    assert camp["counts"] == {"success": 1, "error": 1}  # l'essai réussi est gardé, l'échec refait (et encore raté)
    assert client.post(f"/api/campaigns/{cid}/retry").status_code == 200
    wait_done(client, cid)
    ok = client.post("/api/campaigns", json={"models": ["good-model"], "harnesses": ["direct"],
                                             "prompts": ["support-ticket"], "repetitions": 1}).json()["id"]
    wait_done(client, ok)
    assert client.post(f"/api/campaigns/{ok}/retry").status_code == 400  # rien à relancer


def test_harness_refused_when_context_too_small(client):
    """OpenCode (min_ctx 16 384) avec un modèle Ollama à 4 096 tokens : lancement refusé, avec la marche à suivre."""
    r = client.post("/api/campaigns", json={"models": ["native-model"], "harnesses": ["opencode"],
                                            "prompts": ["support-ticket"], "repetitions": 1})
    assert r.status_code == 400 and "16384" in r.json()["detail"] and "4096" in r.json()["detail"]
    cat = client.get("/api/catalog").json()
    assert next(h for h in cat["harnesses"] if h["id"] == "opencode")["min_ctx"] == 16384
    assert next(h for h in cat["harnesses"] if h["id"] == "direct")["min_ctx"] is None


def test_presets_and_model_governance(client):
    import shutil
    from pathlib import Path
    from app.api.compare import model_meta
    from app.state import settings
    root = Path(__file__).resolve().parent.parent / "config"
    for f in ("presets.yaml", "catalog.yaml"):
        shutil.copy(root / f, settings.config_dir / f)
    ps = {p["id"]: p for p in client.get("/api/catalog").json()["presets"]}
    assert ps["full"]["num_ctx"] == 16384 and ps["full"]["harnesses"] == ["direct", "opencode"]
    assert model_meta("ministral-3:8b")["origin"] == "europe" and model_meta("gemma4:e4b")["origin"] == "usa"
    assert model_meta("pas-un-modele") == {}


def test_criteria_edited_from_the_app(client):
    """Critères modifiés dans l'interface : écrits dans config/criteria.yaml (en-tête gardé), identifiants stables."""
    import shutil
    from pathlib import Path
    import yaml
    from app.state import settings
    shutil.copy(Path(__file__).resolve().parent.parent / "config" / "criteria.yaml", settings.config_dir / "criteria.yaml")
    cur = client.get("/api/criteria").json()
    assert all(c.get("description") for c in cur["communs"])  # chaque critère commun est expliqué
    body = {k: cur[k] for k in ("communs", "harnais", "departements")}
    body["communs"][0]["label"] = "Contrôles du benchmark (modifié)"
    body["communs"].append({"label": "Coût par tâche réussie", "description": "Tokens ÷ réussites", "mesure": "aucune",
                            "max": "1500", "unite": "tokens", "pour": ["modele"]})
    r = client.post("/api/criteria", json=body)
    assert r.status_code == 200, r.text
    text = (settings.config_dir / "criteria.yaml").read_text(encoding="utf-8")
    assert text.startswith("# Critères de comparaison")
    saved = yaml.safe_load(text)["communs"]
    assert saved[0]["id"] == "controles" and saved[0]["label"].endswith("(modifié)")
    assert saved[-1] == {"id": "cout-par-tache-reussie", "label": "Coût par tâche réussie", "description": "Tokens ÷ réussites",
                         "mesure": "aucune", "max": 1500, "unite": "tokens", "pour": ["modele"]}
    body["communs"][-1]["mesure"] = "inventee"
    assert client.post("/api/criteria", json=body).status_code == 400
    body["departements"]["pas-un-domaine"] = {"label": "x", "criteres": []}
    body["communs"][-1]["mesure"] = "aucune"
    assert client.post("/api/criteria", json=body).status_code == 400


def test_model_catalog_lists_doc_models(client):
    import shutil
    from pathlib import Path
    from app.state import settings
    shutil.copy(Path(__file__).resolve().parent.parent / "config" / "catalog.yaml", settings.config_dir / "catalog.yaml")
    d = client.get("/api/model-catalog").json()
    pulls = {v["pull"] for f in d["families"] for v in f["variants"]}
    assert {"ministral-3:8b", "gemma4:e4b", "qwen3.5:9b", "gpt-oss:20b"} <= pulls
    assert any(f["why"] for f in d["families"])  # modèles de la liste non installables en local : raison affichée
    assert client.post("/api/ollama/pull", json={"name": "pas-dans-le-catalogue"}).status_code == 400


def test_requests_from_other_sites_refused(client):
    # Page web piégée (autre site, ou aperçu HTML généré par un modèle : Origin « null ») : actions refusées.
    for origin in ("https://site-malveillant.example", "null"):
        assert client.post("/api/team/sync", headers={"Origin": origin}).status_code == 403
    # Nom de domaine qui pointerait vers 127.0.0.1 (DNS rebinding) : refusé même en lecture.
    assert client.get("/api/campaigns", headers={"Host": "attaquant.example"}).status_code == 403
    # La page de l'app elle-même (même origine) et les outils sans Origin restent acceptés.
    assert client.get("/api/health").status_code == 200
    assert client.post("/api/team/share-all", headers={"Origin": "http://testserver"}).status_code == 400  # désactivé


def test_shared_file_values_are_sanitized():
    from app.api.common import clean_run
    r = clean_run({"tokens_out": "<img src=x onerror=alert(1)>", "repetition": "1", "passed": True, "checks": "x",
                    "model": 3})
    assert r["tokens_out"] is None and r["repetition"] is None and r["passed"] == 1 and r["checks"] == [] and r["model"] == "3"


def test_model_sql_cannot_touch_disk(tmp_path):
    from app.checks import run_checks
    target = tmp_path / "piege.db"
    run_checks(f"```sql\nATTACH DATABASE '{target}' AS x;\nCREATE TABLE x.t(a);\nVACUUM INTO '{target}2';\n```",
               [{"sql_sqlite": {"t": [1, ["t"]]}}])
    assert not target.exists() and not (tmp_path / "piege.db2").exists()


def test_stale_harness_runs_are_flagged_not_removed():
    from app.api.common import stale_harness
    assert stale_harness({"harness": "opencode", "tokens_estimated": 1})       # avant le correctif : à refaire
    assert not stale_harness({"harness": "opencode", "tokens_estimated": 0})   # mesuré via le proxy : bon
    assert not stale_harness({"harness": "direct", "tokens_estimated": 1})     # sans harnais : pas concerné


def test_harness_files_collected_and_checked(client):
    """Le livrable écrit dans un fichier par le harnais est gardé et vérifié ; le lien symbolique est ignoré."""
    import dataclasses
    from app import main
    # Le harnais est un vrai processus : il lui faut un vrai port pour joindre le proxy de mesure de l'app.
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    old = main.manager.s
    main.manager.s = dataclasses.replace(old, proxy_public_url=f"http://127.0.0.1:{port}")
    try:
        _check_fake_agent(client)
    finally:
        main.manager.s = old
        server.should_exit = True


def _check_silent_agent(client):
    """Agent qui écrit son livrable dans un fichier sans répondre de texte : essai gardé, contrôlé sur le fichier."""
    r = client.post("/api/campaigns", json={"models": ["good-model"], "harnesses": ["fake-agent-silent"],
                                            "prompts": ["eng-landing"], "repetitions": 1})
    cid = wait_done(client, r.json()["id"])["id"]
    run = client.get(f"/api/campaigns/{cid}/responses").json()[0]
    assert run["status"] == "success", run["error"]
    assert run["response"] == "" and list(run["files"]["files"]) == ["index.html"] and run["passed"] == 1


def _check_fake_agent(client):
    _check_silent_agent(client)
    r = client.post("/api/campaigns", json={"models": ["good-model"], "harnesses": ["fake-agent", "direct"],
                                            "prompts": ["eng-landing"], "repetitions": 1})
    cid = wait_done(client, r.json()["id"])["id"]
    rs = {x["harness"]: x for x in client.get(f"/api/campaigns/{cid}/responses").json()}
    agent = rs["fake-agent"]
    assert agent["status"] == "success", agent["error"]
    assert list(agent["files"]["files"]) == ["index.html"]  # ni AGENTS.md, ni le lien symbolique
    assert agent["passed"] == 1 and "dans le fichier index.html" in agent["checks"][0]["detail"]
    assert rs["direct"]["passed"] == 0 and rs["direct"]["files"] == {"files": {}, "skipped": []}
    run = client.get(f"/api/runs/{agent['id']}").json()
    assert "<header>" in run["files"]["files"]["index.html"]


def test_harness_catalog(client):
    import shutil
    from pathlib import Path
    from app.state import settings
    shutil.copy(Path(__file__).resolve().parent.parent / "config" / "harness-catalog.yaml", settings.config_dir / "harness-catalog.yaml")
    hs = {h["id"]: h for h in client.get("/api/harness-catalog").json()["harnesses"]}
    assert {"opencode", "mistral-vibe", "codex", "qwen-code", "goose"} <= set(hs)
    assert hs["opencode"]["campaigns"] == "oui" and hs["codex"]["campaigns"] == "oui"  # lu dans harnesses.yaml
    assert hs["gemini-cli"]["campaigns"] is None and "Google" in hs["gemini-cli"]["campaign_why"]
    assert hs["goose"]["method"] == "manual" and hs["goose"]["why"]
    # Seules les entrées installables du catalogue sont acceptées.
    assert client.post("/api/harness/install", json={"id": "goose"}).status_code == 400
    assert "pas encore prêt" in client.post("/api/harness/install", json={"id": "gemini-cli"}).json()["detail"]
    assert client.post("/api/harness/install", json={"id": "rm -rf /"}).status_code == 400


def test_model_display_names():
    from app.api.catalog import model_display
    assert model_display("gemma4:e4b") == "gemma4:e4b"                                     # déjà lisible
    assert model_display("hf.co/quelquun/Mon-Modele-GGUF:Q5_K_M") == "Mon-Modele (Q5_K_M)"  # lien raccourci


def test_proxy_reports_context_cut():
    """Le proxy voit finish_reason = length : l'essai avec harnais est marqué « coupé »."""
    from app.runner import UsageCollector
    from fastapi.testclient import TestClient as TC
    from fastapi import FastAPI as FA
    from app.proxy import make_router
    from app.config import load_models
    col = UsageCollector()
    mini = FA()
    mini.include_router(make_router(col, 10))
    good = next(m for m in load_models() if m["id"] == "good-model")
    col.start("k", {**good, "num_ctx": 4096})
    with TC(mini) as c:
        r = c.post("/proxy/k/v1/chat/completions", json={"model": "x", "stream": True,
                                                          "messages": [{"role": "user", "content": "couper-ici"}]})
        assert r.status_code == 200
    st = col.get("k")
    assert st["cut"] == 1 and st["calls"] == 1 and st["active"] == 0 and st["chunks"] == 2


def test_proxy_caps_max_tokens_and_passes_upstream_errors(client):
    """OpenCode asks for 32,000 tokens: capped at the model's max_output. Without a cap, the upstream refusal
    reaches the harness with its status and message (not an empty stream with status 200)."""
    from app.runner import UsageCollector
    from fastapi.testclient import TestClient as TC
    from fastapi import FastAPI as FA
    from app.proxy import make_router
    from app.config import load_models
    col = UsageCollector()
    mini = FA()
    mini.include_router(make_router(col, 10))
    good = next(m for m in load_models() if m["id"] == "good-model")
    col.start("capped", {**good, "max_output": 1000})
    col.start("uncapped", dict(good))
    req = {"model": "x", "stream": True, "max_tokens": 32000, "messages": [{"role": "user", "content": "hi"}]}
    with TC(mini) as c:
        r = c.post("/proxy/capped/v1/chat/completions", json=req)
        assert r.status_code == 200 and "texte" in r.text and "[DONE]" in r.text
        r = c.post("/proxy/uncapped/v1/chat/completions", json=req)
        assert r.status_code == 400 and "limited to 1000" in r.json()["error"]["message"]
    assert col.get("uncapped")["active"] == 0 and col.get("capped")["active"] == 0


def test_proxy_removes_images_for_a_text_only_model(client):
    """OpenCode sends the screenshots its tools took: replaced by a text for a model marked `images: false`."""
    from app.runner import UsageCollector
    from fastapi.testclient import TestClient as TC
    from fastapi import FastAPI as FA
    from app.proxy import make_router, strip_images, IMAGE_NOTE
    from app.config import load_models
    col = UsageCollector()
    mini = FA()
    mini.include_router(make_router(col, 10))
    good = next(m for m in load_models() if m["id"] == "good-model")
    col.start("text", {**good, "images": False})
    col.start("vision", dict(good))
    shot = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    req = {"model": "x", "stream": True, "messages": [
        {"role": "user", "content": "check the page"},
        {"role": "user", "content": [{"type": "text", "text": "screenshot.png"}, shot]}]}
    with TC(mini) as c:
        assert c.post("/proxy/vision/v1/chat/completions", json=req).status_code == 400  # sent as is
        r = c.post("/proxy/text/v1/chat/completions", json=req)
        assert r.status_code == 200 and "[DONE]" in r.text
    body = {"input": [{"role": "user", "content": [{"type": "input_image", "image_url": "x"}, {"type": "input_text", "text": "a"}]}]}
    assert strip_images(body, True) == 1
    assert body["input"][0]["content"] == [{"type": "input_text", "text": IMAGE_NOTE}, {"type": "input_text", "text": "a"}]


def test_criteria_and_reviews(client):
    """Onglet Comparer : critères lus dans config/criteria.yaml ; avis manuels enregistrés, effacés, refusés si invalides."""
    import shutil
    from pathlib import Path
    from app.api.criteria import _clean_review
    from app.state import settings
    shutil.copy(Path(__file__).resolve().parent.parent / "config" / "criteria.yaml", settings.config_dir)
    cr = client.get("/api/criteria").json()
    assert {c["id"] for c in cr["communs"]} >= {"controles", "qualite"} and cr["prompts"]
    assert all(c["mesure"] in {"controles", "complete", "vitesse", "duree", "surcout", "modele", "manuel", "aucune"}
               for c in cr["communs"] + cr["harnais"])
    assert set(cr["departements"]) >= {p["domain"] for p in cr["prompts"]}  # chaque département du benchmark a sa section

    key = {"prompt_id": "eng-sql", "model": "good-model", "harness": "direct", "pc": "pc-x", "criterion": "qualite"}
    r = client.post("/api/reviews", json={**key, "verdict": "ok", "comment": "  SQL correct  "}).json()
    mine = [x for x in r["reviews"] if x["mine"]]
    assert len(mine) == 1 and mine[0]["verdict"] == "ok" and mine[0]["comment"] == "SQL correct" and mine[0]["author"] == r["me"]
    r = client.post("/api/reviews", json={**key, "verdict": "ko", "comment": ""}).json()  # même clé : remplacé
    assert [x["verdict"] for x in r["reviews"] if x["mine"]] == ["ko"]
    assert r["share"]["available"]  # AUTO_SHARE=0 : gardé sur ce PC, et l'interface le dit
    assert client.get("/api/reviews", params={"prompt_id": "autre"}).json()["reviews"] == []
    r = client.post("/api/reviews", json={**key, "verdict": None, "comment": " "}).json()  # ni avis ni commentaire : effacé
    assert not [x for x in r["reviews"] if x["mine"]]
    assert client.post("/api/reviews", json={**key, "verdict": "peut-être"}).status_code == 400
    assert client.post("/api/reviews", json={**key, "criterion": ""}).status_code == 422
    # Fichier d'avis d'un autre PC abîmé ou piégé : ignoré ou nettoyé.
    assert _clean_review({**key, "verdict": "<b>ok</b>"}) is None  # pas de verdict connu ni de commentaire
    assert _clean_review({**key, "model": 3, "verdict": "ok"}) is None
    assert _clean_review({**key, "verdict": "ok", "comment": "x" * 5000})["comment"] == "x" * 2000



def test_notes_on_a_judge_and_a_model(client):
    """Team notes: one editable note per person and target (judge or model), empty note deletes, shared like reviews."""
    from app.api.notes import _clean_note
    assert client.get("/api/notes", params={"scope": "judge"}).json()["notes"] == []
    r = client.post("/api/notes", json={"scope": "judge", "target": "glm-5.3",
                                         "comment": "  too lenient on facts  "}).json()
    mine = [x for x in r["notes"] if x["mine"]]
    assert len(mine) == 1 and mine[0]["target"] == "glm-5.3" and mine[0]["comment"] == "too lenient on facts"
    assert mine[0]["author"] == r["me"] and r["share"]["available"]  # AUTO_SHARE=0: kept on this PC only
    r = client.post("/api/notes", json={"scope": "judge", "target": "glm-5.3",
                                         "comment": "still too lenient"}).json()  # same key: replaced
    assert [x["comment"] for x in r["notes"] if x["mine"]] == ["still too lenient"]
    assert client.post("/api/notes", json={"scope": "model", "target": "good-model",
                                            "comment": "strong at SQL"}).json()["notes"]
    assert client.get("/api/notes", params={"scope": "model", "target": "native-model"}).json()["notes"] == []
    r = client.post("/api/notes", json={"scope": "model", "target": "good-model", "comment": " "}).json()
    assert not [x for x in r["notes"] if x["mine"]]  # an empty note deletes it
    assert client.get("/api/notes", params={"scope": "wrong"}).status_code == 400
    assert client.post("/api/notes", json={"scope": "wrong", "target": "x", "comment": "y"}).status_code == 422
    assert client.post("/api/notes", json={"scope": "judge", "target": "", "comment": "y"}).status_code == 422
    # A note read from another PC's file is untrusted: only the expected types are kept.
    assert _clean_note({"scope": "judge", "target": "j", "comment": "x", "updated_at": "2026-12-07T10:00:00Z"},
                       "Alice", "pc-b")["comment"] == "x"
    assert _clean_note({"scope": "other", "target": "j", "comment": "x"}, "Alice", "pc-b") is None
    assert _clean_note({"scope": "judge", "target": 3, "comment": "x"}, "Alice", "pc-b") is None
    assert _clean_note({"scope": "judge", "target": "j", "comment": "   "}, "Alice", "pc-b") is None


def test_archive_campaigns(client):
    """History page: archive / unarchive a campaign; the most recent choice wins, also against a teammate's file."""
    import json as _json
    from app.api import archive as m
    a = client.get("/api/archive").json()
    assert a["prompts_version"] and a["share"]["available"]  # AUTO_SHARE=0: kept on this PC only
    r = client.post("/api/archive", json={"key": "20261123_1005_pc-1_c1.json", "archived": True}).json()
    assert r["entries"]["20261123_1005_pc-1_c1.json"]["archived"] is True
    r = client.post("/api/archive", json={"key": "20261123_1005_pc-1_c1.json", "archived": False}).json()
    assert r["entries"]["20261123_1005_pc-1_c1.json"]["archived"] is False
    assert client.post("/api/archive", json={"key": "", "archived": True}).status_code == 422
    # A teammate's newer choice wins over ours, an older one does not
    shared = [{"author": "mate", "pc": "pc-x", "entries": {"20261123_1005_pc-1_c1.json": {"archived": True, "at": "2999-01-01T00:00:00+00:00"},
                                                          "old.json": {"archived": True, "at": "2000-01-01T00:00:00+00:00"}}}]
    client.post("/api/archive", json={"key": "old.json", "archived": False})
    real = m.share.files
    m.share.files = lambda subdir="resultats": shared if subdir == m.ARCHIVE_SUBDIR else real(subdir)
    try:
        e = client.get("/api/archive").json()["entries"]
    finally:
        m.share.files = real
    assert e["20261123_1005_pc-1_c1.json"] == {"archived": True, "by": "mate", "at": "2999-01-01T00:00:00+00:00"}
    assert e["old.json"]["archived"] is False
    assert _json.loads(m._archive_path().read_text(encoding="utf-8"))["entries"]["old.json"]["archived"] is False


def test_judge_grades_in_shared_file_and_history(client):
    """The shared campaign file carries the AI judge grades, and History shows them with the answers."""
    from app.api.common import clean_run
    from app.api.team import _share_payload
    from app.state import db
    cid = db.execute("INSERT INTO campaigns (name, created_at, status, prompts_version, config_json) "
                     "VALUES ('judged', '2026-12-01', 'done', 'v', '{\"judge\": \"glm-5.3\"}')")
    rid = db.execute("INSERT INTO runs (campaign_id, model, harness, prompt_id, domain, repetition, status, response)"
                     " VALUES (?, 'good-model', 'direct', 'support-ticket', 'support', 1, 'success', 'Sorry')", (cid,))
    db.execute("INSERT INTO judgments (run_id, judge, mode, criteria_version, created_at, verdict, scores_json,"
               " issues_json, error, answer_cut) VALUES (?, 'glm-5.3', 'api', 'abc', '2026-12-01T10:00:00', 'partial',"
               " ?, ?, NULL, 0)", (rid, json.dumps([{"id": "empathy", "label": "Empathy", "score": 3}]),
                                   json.dumps(["empathy: cold"])))
    run = next(r for r in _share_payload(cid)["runs"] if r["id"] == rid)
    assert run["judgments"][0]["verdict"] == "partial" and run["judgments"][0]["scores"][0]["score"] == 3
    assert clean_run(json.loads(json.dumps(run)))["judgments"][0]["issues"] == ["empathy: cold"]  # read back on another PC
    resp = client.get(f"/api/campaigns/{cid}/responses").json()
    assert resp[0]["judgments"][0]["judge"] == "glm-5.3" and resp[0]["judgments"][0]["current"] is False


def test_resume_judge_grades_only_answers_left(client, monkeypatch):
    """App closed during the AI judge phase: the button grades again only the answers left, then the campaign ends."""
    import app.api.campaigns as api_c
    import app.campaigns as camp
    from app.state import db
    cid = db.execute("INSERT INTO campaigns (name, created_at, status, prompts_version, config_json) "
                     "VALUES ('cut', '2026-12-04', 'cancelled', 'v', '{\"judge\": \"glm-5.3\"}')")
    ids = [db.execute("INSERT INTO runs (campaign_id, model, harness, prompt_id, domain, repetition, status, response)"
                      " VALUES (?, 'good-model', 'direct', 'support-ticket', 'support', ?, 'success', 'Sorry')", (cid, k))
           for k in (1, 2, 3)]
    grade = ("INSERT OR REPLACE INTO judgments (run_id, judge, mode, criteria_version, created_at, verdict, scores_json, issues_json,"
             " error, answer_cut) VALUES (?, 'glm-5.3', 'api', 'abc', '2026-12-04T10:00:00', ?, '[]', '[]', ?, 0)")
    db.execute(grade, (ids[0], "pass", None))     # graded before the app was closed
    db.execute(grade, (ids[1], "error", "timeout"))  # judge error: to grade again
    assert client.get(f"/api/campaigns/{cid}").json()["judge"]["todo"] == 2
    graded = []

    async def fake_judge(db_, s, collector, c, jid, prog):
        for rid in api_c.manager.to_judge(c, jid):
            graded.append(rid)
            db_.execute(grade, (rid, "pass", None))
    monkeypatch.setattr(camp, "judge_campaign", fake_judge)
    monkeypatch.setattr(api_c, "get_judge", lambda s, j: {"id": j})
    monkeypatch.setattr(api_c, "judge_ready", lambda j: None)
    assert client.post(f"/api/campaigns/{cid}/judge").json() == {"ok": True, "to_judge": 2}
    c = wait_done(client, cid)
    assert sorted(graded) == ids[1:] and c["judge"]["todo"] == 0 and c["status"] == "done"
    assert client.post(f"/api/campaigns/{cid}/judge").status_code == 400  # nothing left
    nojudge = db.execute("INSERT INTO campaigns (name, created_at, status, prompts_version, config_json) "
                         "VALUES ('plain', '2026-12-04', 'done', 'v', '{}')")
    assert client.post(f"/api/campaigns/{nojudge}/judge").status_code == 400


def test_run_cost_measured_wins():
    """Scenario 9: the cost measured by the provider wins (0 included); None -> tokens x price."""
    from app.campaigns import run_cost
    m = {"price_in_per_mtok": 1, "price_out_per_mtok": 2}
    assert run_cost(m, 100, 50, 0.0123) == 0.0123 and run_cost(m, 100, 50, 0.0) == 0.0
    assert run_cost(m, 100, 50, None) == pytest.approx((100 + 100) / 1e6)


OR_KEY = "sk-or-v1-" + "0123456789abcdef" * 4


def _paid_run(db, cid):
    return db.execute("INSERT INTO runs (campaign_id, model, harness, prompt_id, domain, repetition, status) "
                      "VALUES (?, 'vendor/x', 'direct', 'support-ticket', 'support', 1, 'pending')", (cid,))


def test_costs_stored_and_keys_scrubbed(client, monkeypatch):
    """AC5/AC6 storage and scenario 9's failure path: a success stores its measured cost; failed attempts add up
    their cost (measured, or estimated when an attempt has none); an API key printed in an answer or an error is
    redacted before it is written, and again in the shared file."""
    import app.campaigns as camp
    from app.api.team import _share_payload
    from app.runner import RunResult
    from app.state import db, manager
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    model = {"id": "vendor/x", "api": "openai", "price_in_per_mtok": 1.0, "price_out_per_mtok": 2.0}
    cid = db.execute("INSERT INTO campaigns (name, created_at, status, prompts_version, config_json) "
                     "VALUES ('paid', '2026-12-17', 'done', 'v', '{}')")
    prompt, harness = {"id": "support-ticket", "prompt": "p", "checks": []}, {"id": "direct", "type": "direct"}
    calls = iter([])

    async def fake_direct(*a, **kw):
        nxt = next(calls)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt
    monkeypatch.setattr(camp, "run_direct", fake_direct)

    def attempt(*outcomes):
        nonlocal calls
        calls = iter(outcomes)
        rid = _paid_run(db, cid)
        asyncio.run(manager._attempts({"id": rid, "repetition": 1}, rid, model, harness, prompt, "ctx", {}, lambda **u: None))
        return db.one("SELECT * FROM runs WHERE id=?", (rid,))

    ok = attempt(RunResult(f"answer {OR_KEY}", 1.0, 0.1, 100, 50, False, {"cost_usd": 0.0123}))
    assert ok["status"] == "success" and ok["cost_usd"] == 0.0123
    assert OR_KEY not in ok["response"] and "[redacted key]" in ok["response"]
    e1 = RuntimeError(f"upstream error: boom {OR_KEY}")
    e1.usage = {"in": 10, "out": 3, "cost": 0.002}
    e2 = RuntimeError("upstream error: again")
    e2.usage = {"in": 100, "out": 50}  # no measured cost: estimated
    bad = attempt(e1, e2)
    assert bad["status"] == "error" and bad["cost_usd"] == pytest.approx(0.002 + (100 + 100) / 1e6)
    assert (bad["tokens_in"], bad["tokens_out"]) == (110, 53)
    assert OR_KEY not in bad["error"] and "[redacted key]" in bad["error"]
    # Rows written by an older version (not scrubbed) are scrubbed when shared.
    db.execute("UPDATE runs SET response=? WHERE id=?", (f"old {OR_KEY}", ok["id"]))
    db.execute("UPDATE runs SET error=? WHERE id=?", (f"old {OR_KEY}", bad["id"]))
    shared = json.dumps(_share_payload(cid))
    assert OR_KEY not in shared and shared.count("[redacted key]") >= 2


def test_model_not_found_message_in_english(client):
    from app.state import db
    r = client.post("/api/campaigns", json={"models": ["good-model"], "harnesses": ["direct"],
                                            "prompts": ["support-ticket"], "repetitions": 1})
    cid = r.json()["id"]
    wait_done(client, cid)
    rid = db.execute("INSERT INTO runs (campaign_id, model, harness, prompt_id, domain, repetition, status) "
                     "VALUES (?, 'gone/model', 'direct', 'support-ticket', 'support', 1, 'error')", (cid,))
    assert client.post(f"/api/campaigns/{cid}/retry").json()["retried"] == 1
    wait_done(client, cid)
    err = db.one("SELECT error FROM runs WHERE id=?", (rid,))["error"]
    assert err == ("model gone/model not found: removed from Ollama, config/models.yaml or the cloud models, "
                   "or its API key is missing in .env")
