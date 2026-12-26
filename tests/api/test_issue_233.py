"""One client, and so one generated client module, for several hosts or identities (#233)."""

import asyncio
import concurrent.futures

import pytest

from clientele import api, cache
from clientele.graphql import GraphQLClient
from clientele.http import fake_backend
from clientele.testing import ResponseFactory


def make_config(name: str) -> api.BaseConfig:
    return api.BaseConfig(
        base_url=f"https://{name}.example.com",
        headers={"Authorization": name},
        http_backend=fake_backend.FakeHTTPBackend(default_response=ResponseFactory.ok({"from": name})),
    )


def sent_by(config: api.BaseConfig) -> list[str]:
    assert isinstance(config.http_backend, fake_backend.FakeHTTPBackend)
    return [request["kwargs"]["headers"]["Authorization"] for request in config.http_backend.requests]


@pytest.fixture
def default() -> api.BaseConfig:
    return make_config("default")


@pytest.fixture
def client(default) -> api.APIClient:
    return api.APIClient(config=default)


def test_using_applies_only_inside_the_block(client, default):
    party_a, party_b = make_config("a"), make_config("b")

    @client.get("/whoami")
    def whoami(result: dict) -> dict:
        return result

    with client.using(party_a):
        assert whoami() == {"from": "a"}
        with client.using(party_b):
            assert whoami() == {"from": "b"}
        assert client.request("GET", "/whoami", response_map={200: dict}) == {"from": "a"}
    assert whoami() == {"from": "default"}

    assert (sent_by(party_a), sent_by(party_b), sent_by(default)) == (["a", "a"], ["b"], ["default"])


def test_using_ends_after_an_exception(client, default):
    with pytest.raises(RuntimeError), client.using(make_config("a")):
        raise RuntimeError
    assert client.config is default


def test_using_does_not_change_other_clients(client):
    other = api.APIClient(config=make_config("other"))
    with client.using(make_config("a")):
        assert other.config.base_url == "https://other.example.com"


def test_configure_inside_the_block_changes_only_the_clients_own_config(client):
    party_a, new = make_config("a"), make_config("new")
    with client.using(party_a):
        client.configure(config=new)
        assert client.config is party_a
    assert client.config is new


def test_using_makes_one_http_backend_for_a_config(client):
    party_a = api.BaseConfig(base_url="https://a.example.com")
    with client.using(party_a):
        backend = party_a.http_backend
        assert backend is not None
    with client.using(party_a):
        assert party_a.http_backend is backend


@pytest.mark.asyncio
async def test_concurrent_tasks_keep_their_own_config(client, default):
    configs = [make_config(str(number)) for number in range(5)]
    all_inside = asyncio.Barrier(len(configs))

    @client.get("/whoami")
    async def whoami(result: dict) -> dict:
        return result

    async def call(config: api.BaseConfig) -> dict:
        with client.using(config):
            await all_inside.wait()
            # A task started in the block has the config too
            return await asyncio.create_task(whoami())

    results = await asyncio.gather(*(call(config) for config in configs))

    assert results == [{"from": str(number)} for number in range(5)]
    assert sent_by(default) == []


def test_other_threads_do_not_have_the_config(client):
    @client.get("/whoami")
    def whoami(result: dict) -> dict:
        return result

    with concurrent.futures.ThreadPoolExecutor() as pool, client.using(make_config("a")):
        assert pool.submit(whoami).result() == {"from": "default"}


def test_memoize_does_not_share_results_between_configs(client):
    @cache.memoize(ttl=60, backend=cache.MemoryBackend())
    @client.get("/whoami")
    def whoami(result: dict) -> dict:
        return result

    for name in ("a", "b"):
        with client.using(make_config(name)):
            assert whoami() == {"from": name}
    assert whoami() == {"from": "default"}


def test_graphql(default):
    client = GraphQLClient(config=default)
    party_a = make_config("a")

    @client.query("{ from }")
    def whoami(result: dict) -> dict:
        return result

    with client.using(party_a):
        assert whoami() == {"from": "a"}


def test_a_stream_opened_in_the_block_can_be_read_after_it(client):
    party_a = make_config("a")

    @client.get("/lines", streaming_response=True)
    def lines(result: api.Stream[str]) -> api.Stream[str]:
        return result

    assert isinstance(party_a.http_backend, fake_backend.FakeHTTPBackend)
    party_a.http_backend.queue_stream("/lines", ["one\ntwo\n"])
    with client.using(party_a):
        stream = lines()
    with stream:
        assert list(stream) == ["one", "two"]
