"""Proxy de mesure : le harnais parle à /proxy/{run}/v1/..., on relaie vers le serveur de modèles
et on cumule les tokens (champ `usage`) de chaque requête."""
from __future__ import annotations

import json
import time

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .runner import UsageCollector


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


def make_router(collector: UsageCollector, timeout: float) -> APIRouter:
    router = APIRouter()

    @router.api_route("/proxy/{run_key}/v1/{path:path}", methods=["GET", "POST"])
    async def relay(run_key: str, path: str, request: Request):
        st = collector.get(run_key)
        if st is None:
            return JSONResponse({"error": "run inconnu ou terminé"}, status_code=404)
        up = st["upstream"]
        url = up["base_url"].rstrip("/") + "/" + path
        headers = {"Authorization": f"Bearer {up.get('api_key', '')}", "Content-Type": "application/json"}
        raw = await request.body()
        body = json.loads(raw) if raw else None
        # Appels au modèle : API Chat Completions (la plupart des harnais) ou Responses (Codex, accepté par Ollama).
        is_responses = path.startswith("responses")
        is_chat = path.startswith("chat/completions") or is_responses
        streaming = bool(body and body.get("stream"))
        if is_chat and body is not None:
            body["model"] = up["id"]  # le harnais est forcé sur le modèle testé
            if streaming and not is_responses:
                body["stream_options"] = {**body.get("stream_options", {}), "include_usage": True}
            # The harness asks for its own default output length (OpenCode: 32,000 tokens), above what some
            # online models accept (Scaleway glm-5.3: 24,576, HTTP 400 on every call). Capped at the model's limit.
            cap = up.get("max_output") or up.get("max_tokens")
            if cap:
                for k in ("max_tokens", "max_completion_tokens", "max_output_tokens"):
                    if isinstance(body.get(k), int) and body[k] > int(cap):
                        body[k] = int(cap)
            if up.get("images") is False:  # config: text-only model (e.g. the GLM judge)
                strip_images(body, is_responses)
        client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10))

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
                st["steps"].append([t_in, t_out])  # per call: shows which harness step costs the most
                st["seen_usage"] = True

        def usage_of(d: dict):
            # Responses en flux : les tokens arrivent dans l'événement final « response.completed ».
            return d.get("usage") or (d.get("response") or {}).get("usage") if isinstance(d, dict) else None

        if request.method == "GET" or not streaming:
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
                try:
                    data = r.json()
                    add_usage(usage_of(data))
                    watch(data)
                except (ValueError, AttributeError):
                    pass
            try:
                out = r.json() if r.content else {}
            except ValueError:  # erreur d'une API en ligne en texte/HTML (ex. 502) : on la transmet lisible
                out = {"error": r.text[:500]}
            return JSONResponse(out, status_code=r.status_code)

        # The upstream status is only known once the request is sent: an error (HTTP 400, 502...) is passed on
        # with its status and message. Streamed with status 200, the harness only saw a stream with no
        # finish_reason ("OpenAI Chat stream ended without finish_reason") and the real cause was lost.
        st["calls"] += 1
        st["active"] += 1
        try:
            r = await client.send(client.build_request("POST", url, json=body, headers=headers), stream=True)
        except BaseException:
            st["active"] -= 1
            await client.aclose()
            raise
        if r.status_code >= 400:
            try:
                raw_err = await r.aread()
            finally:
                st["active"] -= 1
                await r.aclose()
                await client.aclose()
            try:
                out = json.loads(raw_err) if raw_err else {}
            except ValueError:
                out = {"error": raw_err.decode(errors="replace")[:500]}
            return JSONResponse(out, status_code=r.status_code)

        async def stream():
            try:
                async for line in r.aiter_lines():
                    if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"):
                        st["first_byte"] = st["first_byte"] or time.perf_counter()
                        try:
                            data = json.loads(line[5:])
                            add_usage(usage_of(data))
                            watch(data)
                        except (ValueError, AttributeError):
                            pass
                    yield line + "\n"
            finally:
                st["active"] -= 1
                await r.aclose()
                await client.aclose()

        return StreamingResponse(stream(), media_type="text/event-stream")

    return router
