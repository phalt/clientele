"""`@memoize` must never return the response of a different request."""

import json

import pytest
from werkzeug import Request, Response

from clientele import api, cache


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
