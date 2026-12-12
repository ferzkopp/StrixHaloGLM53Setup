#!/usr/bin/env python3
"""Minimal OpenAI-compatible chat endpoint backed by GitHub Copilot (Copilot SDK).

Used only as an external judge / user simulator for the Inspect benchmark suite.
Each request runs in a fresh, tool-less Copilot session with the request's system
prompt replacing Copilot's own, so the judge sees only the benchmark's instructions.

Listens on 127.0.0.1 only. Auth to Copilot: fine-grained PAT (Copilot Requests
permission) in ./github-token (mode 0600). Every request costs Copilot premium
requests according to the chosen model's multiplier.
"""
import asyncio
import json
import os
import time
import uuid
from pathlib import Path

from aiohttp import web
from copilot import CopilotClient, RuntimeConnection
from copilot.session import PermissionHandler

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("COPILOT_JUDGE_PORT", "8101"))
CONCURRENCY = int(os.environ.get("COPILOT_JUDGE_CONCURRENCY", "2"))
REQUEST_TIMEOUT = float(os.environ.get("COPILOT_JUDGE_TIMEOUT", "1800"))
LOG = HERE / "requests.log"


def flatten(messages):
    """Split OpenAI messages into (system prompt, single prompt text)."""
    def text(content):
        if isinstance(content, str):
            return content
        return "\n".join(p.get("text", "") for p in content or [] if p.get("type") == "text")

    system = "\n\n".join(text(m["content"]) for m in messages if m["role"] in ("system", "developer"))
    turns = [m for m in messages if m["role"] not in ("system", "developer")]
    if len(turns) == 1 and turns[0]["role"] == "user":
        return system, text(turns[0]["content"])
    transcript = "\n\n".join(f"[{m['role']}]\n{text(m.get('content'))}" for m in turns)
    prompt = ("Conversation so far (you are the assistant):\n\n" + transcript +
              "\n\nWrite only the assistant's next message.")
    return system, prompt


EFFORT_FALLBACK = {"max": ["max", "xhigh", "high", None], "xhigh": ["xhigh", "high", None],
                   "high": ["high", None], "medium": ["medium", None], "low": ["low", None]}


async def complete(app, model, system, prompt, effort):
    client = app["client"]
    last_exc = None
    # Not every Copilot model supports every reasoning effort; step down until one is accepted.
    for level in EFFORT_FALLBACK.get(effort, [effort]) if effort else [None]:
        session_cfg = dict(
            model=model,
            system_message={"mode": "replace", "content": system or "You are a helpful assistant."},
            tools={"available_tools": []},
            state={"infinite_sessions": {"enabled": False}},
            permissions={"on_request": PermissionHandler.approve_all},
        )
        if level:
            session_cfg["inference"] = {"reasoning_effort": level}
        try:
            async with app["sem"]:
                async with await client.create_session(**session_cfg) as session:
                    reply = await session.send_and_wait(prompt, timeout=REQUEST_TIMEOUT)  # SDK default is only 60 s
        except Exception as exc:
            if level and "reasoning" in str(exc).lower():
                last_exc = exc
                continue
            raise
        data = getattr(reply, "data", None)
        return getattr(data, "content", None) or ""
    raise last_exc


async def chat_completions(request):
    body = await request.json()
    if body.get("tools"):
        return web.json_response(
            {"error": {"message": "tool calls are not supported by the Copilot judge adapter"}}, status=400)
    model = body.get("model") or "gpt-5-mini"
    system, prompt = flatten(body.get("messages", []))
    started = time.time()
    try:
        content = await complete(request.app, model, system, prompt, body.get("reasoning_effort"))
    except Exception as exc:  # surface errors to Inspect so it retries / records them
        with LOG.open("a") as f:
            f.write(json.dumps({"t": started, "model": model, "error": repr(exc)}) + "\n")
        return web.json_response({"error": {"message": f"copilot error: {exc!r}"}}, status=502)
    with LOG.open("a") as f:
        f.write(json.dumps({"t": started, "model": model, "secs": round(time.time() - started, 1),
                            "prompt_chars": len(prompt), "reply_chars": len(content)}) + "\n")
    return web.json_response({
        "id": "chatcmpl-" + uuid.uuid4().hex, "object": "chat.completion", "created": int(started),
        "model": model,
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    })


async def list_models(request):
    models = await request.app["client"].list_models()
    return web.json_response({"object": "list", "data": [
        {"id": getattr(m, "id", None) or (m.get("id") if isinstance(m, dict) else str(m)), "object": "model"}
        for m in models]})


async def on_startup(app):
    token = (HERE / "github-token").read_text().strip()
    client = CopilotClient(mode="empty", github={"token": token},
                           runtime=RuntimeConnection.for_default(base_directory=str(HERE / "state")))
    await client.__aenter__()
    app["client"] = client
    app["sem"] = asyncio.Semaphore(CONCURRENCY)


async def on_cleanup(app):
    await app["client"].__aexit__(None, None, None)


def main():
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.router.add_post("/v1/chat/completions", chat_completions)
    app.router.add_get("/v1/models", list_models)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    web.run_app(app, host="127.0.0.1", port=PORT, print=None)


if __name__ == "__main__":
    main()
