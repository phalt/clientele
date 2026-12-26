"""Tests for HTTP backend support."""

import pathlib
import ssl

import pytest
import respx

from clientele.api import client as api_client
from clientele.api import config as api_config
from clientele.http import (
    Response,
    aiohttp_backend,
    backends,
    fake_backend,
    httpx_backend,
    niquests_backend,
    requests_backend,
)

BASE_URL = "https://api.example.com"


class TestBackendIntegration:
    """Test integration between backends and API client."""

    @pytest.mark.httpx2(base_url=BASE_URL)
    def test_switching_backends(self, httpx2_mock: respx.Router):
        """Test switching between different backends."""
        # Start with fake backend
        fk_backend = fake_backend.FakeHTTPBackend(
            default_response=Response(
                status_code=200,
                content=b'{"backend": "fake"}',
                headers={"content-type": "application/json"},
            ),
        )
        config_fake = api_config.BaseConfig(
            base_url="https://api.example.com",
            http_backend=fk_backend,
        )
        client_fake = api_client.APIClient(config=config_fake)

        @client_fake.get("/test")
        def test_fake(result: dict) -> dict:
            return result

        result = test_fake()
        assert result == {"backend": "fake"}
        assert len(fk_backend.requests) == 1

        client_fake.close()

        # Switch to httpx backend
        hx_backend = httpx_backend.HttpxHTTPBackend(client_options={"base_url": BASE_URL})
        config_httpx = api_config.BaseConfig(
            base_url=BASE_URL,
            http_backend=hx_backend,
        )
        client_httpx = api_client.APIClient(config=config_httpx)

        @client_httpx.get("/get")
        def test_httpx(result: dict) -> dict:
            return result

        httpx2_mock.get("/get").respond(200, json={"headers": {"test": "value"}})

        result = test_httpx()
        assert "headers" in result

        client_httpx.close()

    @pytest.mark.httpx2(base_url=BASE_URL)
    def test_no_backend_uses_default_httpx(self, httpx2_mock: respx.Router):
        """Test that not providing a backend uses httpx by default."""
        config = api_config.BaseConfig(base_url=BASE_URL)
        client = api_client.APIClient(config=config)

        httpx2_mock.get("/get").respond(200, json={"headers": {"test": "value"}})

        @client.get("/get")
        def test_get(result: dict) -> dict:
            return result

        # Should work with default httpx
        result = test_get()
        assert "headers" in result

        client.close()


class TestVerify:
    """A setting that isn't `False` must never turn off, or ignore, certificate verification."""

    @pytest.mark.parametrize("value, expected", [("", True), (None, True), (True, True), (False, False), ("ca", "ca")])
    def test_only_false_turns_verification_off(self, value, expected):
        assert backends.verify_option(value) is expected

    def test_empty_environment_variable_keeps_verification_on(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("VERIFY", "")
        config = api_config.BaseConfig(base_url=BASE_URL)

        assert config.verify == ""
        assert requests_backend.RequestsHTTPBackend.from_config(config).build_client().verify is True
        assert niquests_backend.NiquestsHTTPBackend.from_config(config).build_client().verify is True
        assert aiohttp_backend.AiohttpHTTPBackend.from_config(config)._ssl is None

    def test_ca_bundle_path_is_used(self, tmp_path: pathlib.Path):
        missing = str(tmp_path / "missing.pem")
        config = api_config.BaseConfig(base_url=BASE_URL, verify=missing)

        assert requests_backend.RequestsHTTPBackend.from_config(config).build_client().verify == missing
        assert niquests_backend.NiquestsHTTPBackend.from_config(config).build_client().verify == missing
        with pytest.raises(FileNotFoundError):
            aiohttp_backend.AiohttpHTTPBackend.from_config(config)

    def test_aiohttp_accepts_a_ca_directory(self, tmp_path: pathlib.Path):
        backend = aiohttp_backend.AiohttpHTTPBackend(base_url=BASE_URL, verify=str(tmp_path))
        assert isinstance(backend._ssl, ssl.SSLContext)


@pytest.mark.parametrize("charset", ["zlib", "idna", "undefined", "no-such-charset"])
def test_a_charset_from_the_server_cannot_break_an_error_response(charset: str):
    stream = backends.StreamResponse(
        status_code=500,
        headers={"Content-Type": f"text/plain; charset={charset}"},
        request_method="GET",
        request_url=BASE_URL,
        chunks=iter([]),
    )
    assert stream.to_response(b"failed").text == "failed"
