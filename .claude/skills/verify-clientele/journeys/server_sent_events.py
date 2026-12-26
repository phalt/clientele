"""Typed events must arrive while the server is still sending, and each failure must have its own exception."""

import asyncio
import os
import time
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from clientele import api
from clientele.api import SSE, AsyncStream, Stream, exceptions

client = api.APIClient(base_url=os.environ["TARGET_URL"])


class Token(BaseModel):
    type: Literal["token"]
    text: str
    sent_at: float


class Usage(BaseModel):
    type: Literal["usage"]
    tokens: int


Chunk = Annotated[Token | Usage, Field(discriminator="type")]
CHAT = SSE(sentinel="[DONE]", ignore_unknown=True)


@client.get("/sse", streaming_response=CHAT)
def chat(result: Stream[Chunk], finish: bool = True) -> Stream[Chunk]:
    return result


@client.get("/sse", streaming_response=CHAT)
async def chat_async(result: AsyncStream[Chunk]) -> AsyncStream[Chunk]:
    return result


@client.get("/sse", streaming_response=SSE(read_timeout=0.1))
def impatient(result: Stream[str], delay: float) -> Stream[str]:
    return result


@client.get("/events", streaming_response=SSE())
def not_events(result: Stream[str]) -> Stream[str]:
    return result


def show(mode: str, chunk: Token | Usage, event_id: str) -> None:
    if isinstance(chunk, Token):
        print(f"{mode}: {chunk.text!r} id={event_id} received {time.time() - chunk.sent_at:.2f}s after it was sent")


async def read_async() -> None:
    async with await chat_async() as chunks:
        async for chunk in chunks:
            show("async", chunk, chunks.last_event_id)


with chat() as chunks:
    print("status before the first event:", chunks.response.status_code)
    for chunk in chunks:
        show("sync", chunk, chunks.last_event_id)
asyncio.run(read_async())

try:
    list(chat(finish=False))
except exceptions.StreamIncomplete as error:
    print("no sentinel:", error)
try:
    list(impatient(delay=1))
except exceptions.StreamTimeout as error:
    print("quiet server:", error)
try:
    not_events()
except exceptions.UnexpectedContentType as error:
    print("error at the call:", error)
