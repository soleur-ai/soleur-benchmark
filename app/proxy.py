"""Proxy de mesure : le harnais parle à /proxy/{run}/v1/..., on relaie vers le serveur de modèles
et on cumule les tokens (champ `usage`) de chaque requête."""
from __future__ import annotations

import copy
import json
import re
import time
from urllib.parse import unquote

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .runner import (ACCOUNT_ERRORS, UsageCollector, call_cost, clean_message, is_terminal, json_error_message,
                     stream_error, upstream_error)


IMAGE_PARTS = ("image_url", "input_image", "image")
IMAGE_NOTE = ("[Image removed by the benchmark app: this model reads text only. Check the page from its HTML, CSS "
              "and the browser's measures (sizes, console, PDF page count), not from screenshots.]")


def strip_images(body: dict, responses: bool) -> int:
    """Replaces every image part of the messages with a short text (Chat: messages, Responses: input).
    A harness sends the screenshots its tools took (OpenCode's read tool); a text-only model refuses the whole
    request (Scaleway glm-5.3: HTTP 400 "not a multimodal model"). Returns the number of images removed."""
    note = {"type": "input_text" if responses else "text", "text": IMAGE_NOTE}
    removed = 0
    for msg in body.get("input" if responses else "messages") or []:
        if isinstance(msg, dict) and isinstance(msg.get("content"), list):
            parts = []
            for part in msg["content"]:
                if isinstance(part, dict) and part.get("type") in IMAGE_PARTS:
                    removed += 1
                    parts.append(dict(note))
                else:
                    parts.append(part)
            msg["content"] = parts
    return removed


# The only upstream paths a harness may reach: model calls and the model list. Anything else (OpenRouter /key,
# /credits, the uncounted legacy /completions…) gets a 404 and never reaches the provider with the paid key.
CHAT_PATHS = ("chat/completions", "responses")
_MODEL_PATH = re.compile(r"models/[A-Za-z0-9._:~/-]{1,200}")
NOT_RELAYED = {"error": {"code": 404, "message": "path not relayed by the benchmark proxy"}}
NOT_AN_OBJECT = {"error": {"code": 400, "message": "the request body must be a JSON object"}}


def alias_entry(alias: str) -> dict:
    """The model the harness was given (harness_model_id), as listed by GET models and answered for GET models/<alias>:
    the upstream only knows the real id."""
    return {"id": alias, "object": "model", "owned_by": "bench"}


def relayed(method: str, path: str) -> bool:
    if ".." in path or ".." in unquote(path):
        return False
    if method == "POST":
        return path in CHAT_PATHS
    return method == "GET" and (path == "models" or bool(_MODEL_PATH.fullmatch(path)))


def error_body(up: dict, status: int, raw: bytes) -> dict:
    """Error relayed to the harness, rebuilt from its code and message only. 401/402: fixed text (OpenRouter's 402
    tells the account's balance); any other key (OpenRouter `metadata`: flagged prompt excerpt, raw upstream error,
    headers) is dropped, because a harness may print it and its output is stored and shared."""
    msg = upstream_error(up, status) or json_error_message(raw)
    if msg is None:
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            data = None
        err = data.get("error") if isinstance(data, dict) else None
        msg = clean_message(err if isinstance(err, str) else raw.decode("utf-8", "replace") or f"HTTP {status}")
    return {"error": {"code": status, "message": msg}}


def error_frame(d: dict, code: int | None, msg: str) -> dict:
    """A mid-stream error frame rebuilt from its code and message only, in the shape of its API."""
    err = {"code": code if code is not None else "error", "message": msg}
    if d.get("type") == "error":
        return {"type": "error", **err}
    if d.get("type") == "response.failed" or isinstance(d.get("response"), dict):
        return {"type": "response.failed", "response": {"status": "failed", "error": err}}
    return {"error": err, "choices": [{"index": 0, "delta": {}, "finish_reason": "error"}]}


def make_router(collector: UsageCollector, timeout: float) -> APIRouter:
    router = APIRouter()

    @router.api_route("/proxy/{run_key}/v1/{path:path}", methods=["GET", "POST"])
    async def relay(run_key: str, path: str, request: Request):
        st = collector.get(run_key)
        if st is None:
            return JSONResponse({"error": "run inconnu ou terminé"}, status_code=404)
        if not relayed(request.method, path):
            return JSONResponse(NOT_RELAYED, status_code=404)
        alias = st.get("alias")
        if alias and path == f"models/{alias}":
            return JSONResponse(alias_entry(alias))
        up = st["upstream"]
        url = up["base_url"].rstrip("/") + "/" + path
        headers = {"Authorization": f"Bearer {up.get('api_key', '')}", "Content-Type": "application/json"}
        # Appels au modèle : API Chat Completions (la plupart des harnais) ou Responses (Codex, accepté par Ollama).
        is_responses = path == "responses"
        is_chat = request.method == "POST"
        body = None  # GET: no body relayed
        if is_chat:
            # Only an object can be forced onto the tested model and cleaned (strip_body, extra_body): anything else
            # (array, scalar, invalid JSON) never reaches the provider with the paid key.
            try:
                body = json.loads(await request.body())
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return JSONResponse(NOT_AN_OBJECT, status_code=400)
        streaming = bool(is_chat and body.get("stream"))
        if is_chat:
            # The harness asks for its own default output length (OpenCode: 32,000 tokens), above what some
            # online models accept (Scaleway glm-5.3: 24,576, HTTP 400 on every call). Capped at the model's limit.
            cap = up.get("max_output") or up.get("max_tokens")
            if cap:
                for k in ("max_tokens", "max_completion_tokens", "max_output_tokens"):
                    if isinstance(body.get(k), int) and body[k] > int(cap):
                        body[k] = int(cap)
            if up.get("images") is False:  # config: text-only model (e.g. the GLM judge)
                strip_images(body, is_responses)
            # Fields that change which model answers or the test conditions (fallback models, web search,
            # presets) are removed, then the provider's own fields are set: ours replace the harness's.
            for k in up.get("strip_body") or []:
                body.pop(k, None)
            if up.get("extra_body"):
                body.update(copy.deepcopy(up["extra_body"]))
            # Set last: an extra_body never replaces the tested model or the usage report the cost is read from.
            body["model"] = up["id"]  # le harnais est forcé sur le modèle testé
            if streaming and not is_responses:
                so = body.get("stream_options")
                body["stream_options"] = {**(so if isinstance(so, dict) else {}), "include_usage": True}
        client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10), follow_redirects=False)

        def watch(data: dict):
            """Réponse coupée par la fenêtre de contexte (finish_reason = length) et morceaux générés (≈ tokens)."""
            for ch in data.get("choices") or []:
                if not isinstance(ch, dict):
                    continue
                if ch.get("finish_reason") == "length":
                    st["cut"] += 1
                delta = ch.get("delta") if isinstance(ch.get("delta"), dict) else {}
                if any(delta.get(k) for k in ("content", "reasoning_content", "reasoning", "tool_calls")):
                    st["chunks"] += 1

        def add_usage(usage: dict | None):
            if isinstance(usage, dict) and usage:  # Chat : prompt/completion_tokens ; Responses : input/output_tokens
                t_in = usage.get("prompt_tokens") or usage.get("input_tokens") or 0
                t_out = usage.get("completion_tokens") or usage.get("output_tokens") or 0
                st["in"] += t_in
                st["out"] += t_out
                st["cost"] += call_cost(up, usage)
                st["steps"].append([t_in, t_out])  # per call: shows which harness step costs the most
                st["seen_usage"] = True

        def usage_of(d: dict):
            # Responses en flux : les tokens arrivent dans l'événement final « response.completed ».
            return d.get("usage") or (d.get("response") or {}).get("usage") if isinstance(d, dict) else None

        def send_seq() -> int:
            st["calls_seq"] += 1
            return st["calls_seq"]

        def record(seq: int, outcome: str, msg: str | None = None):
            st["outcomes"][seq] = (outcome, msg)
            if outcome == "failed":
                st["last_error"] = msg

        def check_frame(seq: int, data: dict) -> dict | None:
            """Records the call's outcome from a parsed frame; returns the rebuilt frame for an error frame."""
            err = stream_error(data)
            if err:
                code, msg = err
                msg = upstream_error(up, code) or msg
                record(seq, "failed", msg)
                return error_frame(data, code, msg)
            if is_terminal(data):
                record(seq, "ok")
            return None

        if request.method == "GET" or not streaming:
            seq = send_seq() if is_chat else 0
            if is_chat:
                st["active"] += 1
            try:
                r = await client.request(request.method, url, json=body, headers=headers)
            finally:
                await client.aclose()
                if is_chat:
                    st["active"] -= 1
            if is_chat:
                st["calls"] += 1
                st["first_byte"] = st["first_byte"] or time.perf_counter()
            if r.status_code >= 300:  # error (or a redirect, never followed): code and message only
                out = error_body(up, r.status_code, r.content)
                if is_chat and r.status_code in ACCOUNT_ERRORS:
                    record(seq, "failed", out["error"]["message"])
                return JSONResponse(out, status_code=r.status_code)
            try:
                out = r.json() if r.content else {}
            except ValueError:
                out = {}
            if is_chat and isinstance(out, dict):
                add_usage(usage_of(out))
                watch(out)
                rebuilt = check_frame(seq, out)
                if rebuilt is not None:
                    out = rebuilt
                elif seq not in st["outcomes"]:
                    record(seq, "ok")  # a complete non-streamed answer
            if (path == "models" and alias and isinstance(out, dict) and isinstance(out.get("data"), list)
                    and alias not in {m.get("id") for m in out["data"] if isinstance(m, dict)}):
                # A harness that checks its model name in the list finds the name it was given.
                out["data"].append(alias_entry(alias))
            return JSONResponse(out, status_code=r.status_code)

        # The upstream status is only known once the request is sent: an error (HTTP 400, 502...) is passed on
        # with its status and message. Streamed with status 200, the harness only saw a stream with no
        # finish_reason ("OpenAI Chat stream ended without finish_reason") and the real cause was lost.
        st["calls"] += 1
        st["active"] += 1
        seq = send_seq()
        try:
            r = await client.send(client.build_request("POST", url, json=body, headers=headers), stream=True)
        except BaseException:
            st["active"] -= 1
            await client.aclose()
            raise
        if r.status_code >= 300:
            try:
                raw_err = await r.aread()
            finally:
                st["active"] -= 1
                await r.aclose()
                await client.aclose()
            out = error_body(up, r.status_code, raw_err)
            if r.status_code in ACCOUNT_ERRORS:
                record(seq, "failed", out["error"]["message"])
            return JSONResponse(out, status_code=r.status_code)

        async def stream():
            try:
                async for line in r.aiter_lines():
                    if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
                        st["first_byte"] = st["first_byte"] or time.perf_counter()
                        try:
                            data = json.loads(line[5:])
                        except ValueError:
                            data = None
                        if isinstance(data, dict):
                            add_usage(usage_of(data))
                            watch(data)
                            # Outcome recorded BEFORE the frame is passed on: a harness that exits right after
                            # it cannot beat the record.
                            rebuilt = check_frame(seq, data)
                            if rebuilt is not None:
                                line = "data: " + json.dumps(rebuilt)
                    yield line + "\n"
            finally:
                st["active"] -= 1
                await r.aclose()
                await client.aclose()

        return StreamingResponse(stream(), media_type="text/event-stream")

    return router
