"""`@memoize` must never return the response of a different request."""

import datetime
import json

import pytest
from werkzeug import Request, Response

from clientele import api, cache, retries


@pytest.fixture
def server(httpserver):
    def describe(request: Request) -> Response:
        body = {"url": request.full_path, "user": request.headers.get("Authorization")}
        return Response(json.dumps(body), content_type="application/json")

    httpserver.expect_request("/one/item").respond_with_handler(describe)
    httpserver.expect_request("/two/item").respond_with_handler(describe)
    return httpserver


def memoized_get(server, base_path="/one", **config):
    client = api.APIClient(config=api.BaseConfig(base_url=server.url_for(base_path), **config))

    @cache.memoize(ttl=60, backend=config.get("cache_backend"))
    @client.get("/item")
    def get_item(result: dict, page: int = 1) -> dict:
        return result

    return get_item


def test_the_same_request_is_cached(server):
    get_item = memoized_get(server)

    assert get_item() == get_item()
    assert len(server.log) == 1


def test_clients_of_different_apis_do_not_share_responses(server):
    first, second = memoized_get(server, "/one"), memoized_get(server, "/two")

    assert first()["url"].startswith("/one/item")
    assert second()["url"].startswith("/two/item")


def test_users_do_not_share_responses(server):
    get_item = memoized_get(server)

    assert get_item(headers={"Authorization": "alice"})["user"] == "alice"
    assert get_item(headers={"Authorization": "bob"})["user"] == "bob"


def test_clients_with_different_credentials_do_not_share_responses(server):
    alice = memoized_get(server, headers={"Authorization": "alice"})
    bob = memoized_get(server, headers={"Authorization": "bob"})

    assert alice()["user"] == "alice"
    assert bob()["user"] == "bob"


def test_credentials_are_not_in_the_key(server):
    class RecordingBackend(cache.MemoryBackend):
        keys: list[str] = []

        def set(self, key, value, ttl=None):
            self.keys.append(key)
            super().set(key, value, ttl)

    backend = RecordingBackend()
    memoized_get(server, cache_backend=backend)(headers={"Authorization": "Bearer hunter2"})

    assert len(backend.keys) == 1
    assert "hunter2" not in backend.keys[0]


def test_extra_query_arguments_do_not_hide_the_others(server):
    get_item = memoized_get(server)

    assert "page=1" in get_item(1, sort="name")["url"]
    assert "page=2" in get_item(2, sort="name")["url"]
    assert "sort=age" in get_item(2, sort="age")["url"]


def test_retry_between_memoize_and_the_request(server):
    def build(base_path):
        client = api.APIClient(base_url=server.url_for(base_path))

        @cache.memoize(ttl=60)
        @retries.retry(attempts=2)
        @client.get("/item")
        def get_item(result: dict) -> dict:
            return result

        return get_item

    assert build("/one")()["url"].startswith("/one/item")
    assert build("/two")()["url"].startswith("/two/item")


def test_values_that_json_does_not_have(server):
    client = api.APIClient(base_url=server.url_for("/one"))

    @cache.memoize(ttl=60)
    @client.get("/item")
    def get_item(result: dict, dates: list[datetime.date]) -> dict:
        return result

    assert "dates=2026-01-02" in get_item([datetime.date(2026, 1, 2)])["url"]


def test_functions_with_different_results_do_not_share_responses(server):
    client = api.APIClient(base_url=server.url_for("/one"))

    @cache.memoize(ttl=60)
    @client.get("/item")
    def get_item(result: dict) -> dict:
        return result

    @cache.memoize(ttl=60)
    @client.get("/item")
    def get_url(result: dict) -> str:
        return result["url"]

    assert get_item()["url"].startswith("/one/item")
    assert get_url().startswith("/one/item")
