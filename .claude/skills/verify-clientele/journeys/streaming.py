"""Items must arrive while the server is still sending, not all at the end."""

import asyncio
import os
import time
from collections.abc import AsyncIterator, Iterator

from pydantic import BaseModel

from clientele import api, http

client = api.APIClient(base_url=os.environ["TARGET_URL"])


class Event(BaseModel):
    id: int
    sent_at: float


@client.get("/events", streaming_response=True)
def events(result: Iterator[Event], count: int) -> Iterator[Event]:
    return result


@client.get("/events", streaming_response=True)
async def events_async(result: AsyncIterator[Event], count: int) -> AsyncIterator[Event]:
    return result


@client.get("/missing", streaming_response=True)
def missing(result: Iterator[Event]) -> Iterator[Event]:
    return result


def show(mode: str, event: Event) -> None:
    print(f"{mode}: id={event.id} received {time.time() - event.sent_at:.2f}s after it was sent")


async def read_async() -> None:
    async for event in await events_async(count=3):
        show("async", event)


for event in events(count=3):
    show("sync", event)
asyncio.run(read_async())
try:
    missing()
except http.HTTPStatusError as error:
    print("error at the call:", error)
