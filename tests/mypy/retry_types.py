"""`test_mypy_plugin.py` checks this file with mypy. Nothing runs it."""

from typing_extensions import assert_type

from clientele import api, cache, retries

client = api.APIClient(base_url="http://example.com")


@retries.retry(attempts=2)
@client.get("/users/{user_id}")
def get_name(result: str, user_id: int) -> str:
    return result


@cache.memoize(ttl=60)
@retries.retry(attempts=2)
@client.get("/users/{user_id}")
async def get_name_async(result: str, user_id: int) -> str:
    return result


async def usage() -> None:
    assert_type(get_name(user_id=1), str)
    assert_type(await get_name_async(user_id=1), str)
    get_name(user_id="one")
