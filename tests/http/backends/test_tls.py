"""`verify`, with a real TLS connection to a server that has its own certificate authority."""

import asyncio
import pathlib
import ssl
import typing

import pytest
import pytest_httpserver
import trustme

from clientele import api
from clientele.http import aiohttp_backend, httpx_backend, niquests_backend, requests_backend
from tests import tls

SYNC_BACKENDS = [
    httpx_backend.HttpxHTTPBackend,
    requests_backend.RequestsHTTPBackend,
    niquests_backend.NiquestsHTTPBackend,
]
ASYNC_BACKENDS = [
    httpx_backend.HttpxHTTPBackend,
    niquests_backend.NiquestsHTTPBackend,
    aiohttp_backend.AiohttpHTTPBackend,
]


@pytest.fixture(scope="module")
def authority() -> trustme.CA:
    return trustme.CA()


@pytest.fixture(scope="module")
def ca_bundle(authority: trustme.CA, tmp_path_factory: pytest.TempPathFactory) -> str:
    path: pathlib.Path = tmp_path_factory.mktemp("tls") / "ca.pem"
    authority.cert_pem.write_to_path(path)
    return str(path)


@pytest.fixture(scope="module")
def base_url(authority: trustme.CA) -> typing.Iterator[str]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    authority.issue_cert("localhost").configure_cert(context)
    with pytest_httpserver.HTTPServer(host="localhost", ssl_context=context) as server:
        server.expect_request("/").respond_with_json({"ok": True})
        yield f"https://localhost:{server.port}"


@pytest.fixture(autouse=True)
def no_ca_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # The libraries use these in place of `verify`, which would hide the result
    for name in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR", "VERIFY"):
        monkeypatch.delenv(name, raising=False)


def _config(backend: typing.Any, base_url: str, **options: typing.Any) -> api.BaseConfig:
    config = api.BaseConfig(base_url=base_url, **options)
    config.http_backend = backend.from_config(config)
    return config


def _get(backend: typing.Any, base_url: str, **options: typing.Any) -> typing.Any:
    client = api.APIClient(config=_config(backend, base_url, **options))
    try:
        return client.request("GET", "/", response_map={200: dict})
    finally:
        client.close()


def _get_async(backend: typing.Any, base_url: str, **options: typing.Any) -> typing.Any:
    async def get() -> typing.Any:
        client = api.APIClient(config=_config(backend, base_url, **options))
        try:
            return await client.arequest("GET", "/", response_map={200: dict})
        finally:
            await client.aclose()

    return asyncio.run(get())


CALLS = [pytest.param(_get, backend, id=f"sync-{backend.__name__}") for backend in SYNC_BACKENDS] + [
    pytest.param(_get_async, backend, id=f"async-{backend.__name__}") for backend in ASYNC_BACKENDS
]


@pytest.mark.parametrize("get, backend", CALLS)
class TestVerify:
    @pytest.mark.parametrize("verify", [True, ""])
    def test_refuses_an_unknown_authority(self, get, backend, base_url: str, verify: bool | str):
        with pytest.raises(Exception, check=tls.is_certificate_refusal):
            get(backend, base_url, verify=verify)

    def test_refuses_with_an_empty_environment_variable(
        self, get, backend, base_url: str, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("VERIFY", "")
        with pytest.raises(Exception, check=tls.is_certificate_refusal):
            get(backend, base_url)

    def test_accepts_the_authority_in_the_ca_bundle(self, get, backend, base_url: str, ca_bundle: str):
        assert get(backend, base_url, verify=ca_bundle) == {"ok": True}

    def test_false_turns_verification_off(self, get, backend, base_url: str):
        assert get(backend, base_url, verify=False) == {"ok": True}
