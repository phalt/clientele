"""
The API that a verification run calls: the FastAPI example server, plus routes the example doesn't have.

`sandbox.py up` starts this. It writes every request it receives to a JSONL file, so a run can prove
what clientele sent, not only what it returned.
"""

from __future__ import annotations

import asyncio
import collections
import json
import os
import pathlib
import socket
import sys
import time
import typing

import fastapi
import uvicorn
from fastapi import responses

REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO_ROOT))

from server_examples.fastapi.main import app  # noqa: E402

run_id, request_log = sys.argv[1], pathlib.Path(sys.argv[2])
calls: collections.Counter[str] = collections.Counter()


@app.middleware("http")
async def record(request: fastapi.Request, call_next: typing.Any) -> typing.Any:
    if request.url.path != "/_sandbox":
        body = (await request.body()).decode("utf-8", "replace")
        entry = {"method": request.method, "path": request.url.path, "query": request.url.query, "body": body}
        entry["accept"] = request.headers.get("accept", "")
        with request_log.open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")
    return await call_next(request)


# These routes aren't in the OpenAPI document, so the generated client is the one a user of the example gets


@app.get("/_sandbox", include_in_schema=False)
def identity() -> dict[str, typing.Any]:
    return {"run_id": run_id, "pid": os.getpid()}


@app.get("/events", include_in_schema=False)
async def events(count: int = 3, delay: float = 0.3) -> responses.StreamingResponse:
    """One JSON line every `delay` seconds."""

    async def lines() -> typing.AsyncIterator[str]:
        for number in range(count):
            yield json.dumps({"id": number, "sent_at": time.time()}) + "\n"
            await asyncio.sleep(delay)

    return responses.StreamingResponse(lines(), media_type="application/x-ndjson")


@app.get("/sse", include_in_schema=False)
async def server_sent_events(delay: float = 0.3, finish: bool = True) -> responses.StreamingResponse:
    """A comment, a token every `delay` seconds, an event of an unknown type, and `[DONE]` if `finish` is true."""

    async def blocks() -> typing.AsyncIterator[str]:
        yield ": keep-alive\n\n"
        for number in range(3):
            data = json.dumps({"type": "token", "text": f"café {number}", "sent_at": time.time()})
            yield f"id: {number}\ndata: {data}\n\n"
            await asyncio.sleep(delay)
        yield 'data: {"type": "added-later"}\n\n'
        if finish:
            yield "data: [DONE]\n\n"

    return responses.StreamingResponse(blocks(), media_type="text/event-stream")


@app.get("/flaky/{key}", include_in_schema=False)
def flaky(key: str, failures: int = 2) -> responses.JSONResponse:
    """503 for the first `failures` calls with this key, then 200."""
    calls[key] += 1
    failed = calls[key] <= failures
    return responses.JSONResponse({"key": key, "call": calls[key]}, status_code=503 if failed else 200)


if __name__ == "__main__":
    # Port 0 gives each run its own free port. The first line of the output tells `sandbox.py` which.
    listener = socket.create_server(("127.0.0.1", 0))
    print(json.dumps({"url": f"http://127.0.0.1:{listener.getsockname()[1]}"}), flush=True)
    uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[listener])
