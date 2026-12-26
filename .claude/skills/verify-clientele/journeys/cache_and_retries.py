"""Compare what the caller sees here with what the server received, in evidence/requests.jsonl."""

import os
import uuid

from clientele import api, cache, http, retries

client = api.APIClient(base_url=os.environ["TARGET_URL"])
# The server counts calls for each key, so a new one makes this script repeatable
key = uuid.uuid4().hex[:8]


@cache.memoize(ttl=60)
@client.get("/users/{user_id}")
def get_user(result: dict[str, object], user_id: int, tag: str) -> dict[str, object]:
    return result


@retries.retry(attempts=3)
@client.get("/flaky/{name}")
def flaky(result: dict[str, object], name: str, failures: int) -> dict[str, object]:
    return result


print("key:", key)
print("cached:", get_user(user_id=1, tag=key) == get_user(user_id=1, tag=key))
print("another user:", get_user(user_id=2, tag=key)["name"])
print("retried:", flaky(name=f"{key}-ok", failures=2))
try:
    flaky(name=f"{key}-bad", failures=9)
except http.HTTPStatusError as error:
    print("gave up:", error)
