"""Soleur Bench server.

This file only wires things together:
  1. startup / shutdown (resume campaigns, fetch the team's results in the background);
  2. a security check on every request (the app has no password: it must only answer this PC);
  3. the HTTP routes, one router per area in app/api/;
  4. the interface: app/static (index.html + one HTML file per page, CSS, JavaScript).

Shared objects (settings, database, campaign manager, GitHub sharing) live in app/state.py.
"""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import (
    archive,
    campaigns,
    catalog,
    compare,
    criteria,
    notes,
    ollama,
    leaderboard,
    summaries,
    runs,
    system,
    team,
    usage,
)
from .api.team import refresh_team, share_campaign
from .cloud import make_router as cloud_router
from .config import _load_yaml
from .harness_install import make_router as harness_router
from .judge import make_router as judge_router
from .proxy import make_router as proxy_router
from .state import STATIC, collector, current_machine, db, manager, settings

# A campaign that ends is shared with the team (branch `resultats`).
manager.on_finished = share_campaign


@asynccontextmanager
async def lifespan(_: FastAPI):
    manager.recover()  # campaigns cut by a restart go on
    db.execute("UPDATE campaigns SET share_status='erreur', share_error='interrompu par un redémarrage' "
               "WHERE share_status='en cours'")
    refresh = asyncio.create_task(refresh_team())  # team results, in the background (does not slow the start)
    asyncio.get_running_loop().run_in_executor(None, current_machine)
    yield
    refresh.cancel()


app = FastAPI(title="Soleur Bench", lifespan=lifespan)


# ---------- Security: answer this PC only ----------
# - Host: refuse a domain name pointing to 127.0.0.1 ("DNS rebinding": a trapped web page would read the data and
#   drive the app). ALLOWED_HOSTS=name1,name2 allows other names.
# - Origin: an action (POST, DELETE…) coming from another web page is refused, including an HTML page made by a model
#   and shown as a preview (Origin "null"). Harnesses and curl send no Origin: accepted.
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "host.docker.internal"} | {
    h.strip() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()}


@app.middleware("http")
async def local_only(request, call_next):
    host = request.headers.get("host", "")
    name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
    if name not in ALLOWED_HOSTS:
        return JSONResponse({"detail": f"hôte refusé : {host} (ALLOWED_HOSTS pour l'autoriser)"}, status_code=403)
    origin = request.headers.get("origin")
    is_action = request.method not in ("GET", "HEAD", "OPTIONS")
    if is_action and origin is not None and origin not in (f"http://{host}", f"https://{host}"):
        return JSONResponse({"detail": "action refusée : demande venant d'une autre page web"}, status_code=403)
    return await call_next(request)


# ---------- HTTP routes ----------
for area in (ollama, catalog, campaigns, team, compare, leaderboard, summaries, criteria, notes, archive, runs, usage,
             system):
    app.include_router(area.router)

# Measuring proxy between a harness and the model (counts tokens and time of every request).
app.include_router(proxy_router(collector, max(settings.request_timeout, settings.harness_timeout)))
# Harness installer (config/harness-catalog.yaml).
app.include_router(harness_router(settings.config_dir))
# Cloud models search (Scaleway, OpenRouter). The ids of config/models.yaml are already offered: neither added nor removed.
app.include_router(cloud_router(
    settings,
    lambda: [m["id"] for m in _load_yaml(settings.config_dir / "models.yaml").get("models", [])],
    lambda: bool(manager.tasks)))


def _reshare_after_judgment(cid: int) -> None:
    """An answer of an already shared campaign was graded: push the file again (same file, never counted twice)."""
    c = db.one("SELECT status, share_status FROM campaigns WHERE id=?", (cid,))
    if c and c["share_status"] == "ok" and c["status"] != "running":
        asyncio.create_task(share_campaign(cid, c["status"], manual=True))


# AI judge (config/judge.yaml, prompts/evaluation.yaml).
app.include_router(judge_router(db, settings, collector, _reshare_after_judgment))


# ---------- Interface ----------
class NoCacheStatic(StaticFiles):
    """Files of /static: the browser checks them again on every load (ETag), so a git pull is seen at once."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/static", NoCacheStatic(directory=STATIC), name="static")
app.include_router(system.page_router)  # "/": the page (index.html with the HTML of every tab)
