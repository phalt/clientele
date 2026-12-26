from __future__ import annotations

import contextlib
import http.cookiejar
import typing

import httpx2

from clientele.http import backends, cookies, response


class HttpxHTTPBackend(backends.HTTPBackend):
    """Default HTTP backend using the httpx library.

    This is the default backend for clientele and provides full support
    for synchronous and asynchronous HTTP requests using httpx2.

    This backend converts httpx2.Response objects to generic clientele.http.Response
    objects to maintain abstraction from the underlying HTTP library.

    Args:
        client_options: Dictionary of options to pass to httpx2.Client and httpx2.AsyncClient.
            See https://www.python-httpx2.org/api/#client for available options.
        persist_cookies: Whether to store the cookies of responses and send them with later requests.
            The `cookies` in `client_options` are always sent. If they are a `CookieJar`, it is used
            as it is, so its own policy decides what to store.
    """

    _sync_client: httpx2.Client | None = None
    _async_client: httpx2.AsyncClient | None = None

    def __init__(self, client_options: dict[str, typing.Any] | None = None, persist_cookies: bool = False) -> None:
        self.client_options = client_options or {}
        self.persist_cookies = persist_cookies

    @classmethod
    def from_config(cls, config: typing.Any) -> "HttpxHTTPBackend":
        return cls(
            client_options={
                "base_url": config.base_url,
                "headers": config.headers,
                "timeout": config.timeout,
                "follow_redirects": config.follow_redirects,
                "verify": config.verify,
                "http2": config.http2,
            },
            persist_cookies=config.persist_cookies,
        )

    def build_client(self) -> httpx2.Client:
        """Build and return a synchronous httpx2.Client."""
        if not self._sync_client:
            self._sync_client = httpx2.Client(**self.client_options)
            self._limit_cookies(self._sync_client)
        return self._sync_client

    def build_async_client(self) -> httpx2.AsyncClient:
        """Build and return an asynchronous httpx2.AsyncClient."""
        if not self._async_client:
            self._async_client = httpx2.AsyncClient(**self.client_options)
            self._limit_cookies(self._async_client)
        return self._async_client

    def _limit_cookies(self, client: httpx2.Client | httpx2.AsyncClient) -> None:
        if not self.persist_cookies and not isinstance(self.client_options.get("cookies"), http.cookiejar.CookieJar):
            client.cookies.jar.set_policy(cookies.SendOnlyPolicy())

    @staticmethod
    def convert_to_response(native_response: typing.Any) -> response.Response:
        """Convert an httpx2.Response to a generic clientele Response.

        Args:
            native_response: An httpx2.Response object

        Returns:
            A generic clientele.http.Response object
        """
        # Accept any httpx2.Response or response-like object
        httpx_response = native_response

        # Handle case where request might not be set (e.g., in tests)
        request_method = httpx_response.request.method
        request_url = str(httpx_response.request.url)

        return response.Response(
            status_code=httpx_response.status_code,
            headers=dict(httpx_response.headers),
            content=httpx_response.content,
            text=httpx_response.text,
            request_method=request_method,
            request_url=request_url,
        )

    def _adapt_request(self, url: str, kwargs: dict[str, typing.Any]) -> str:
        """
        Return the URL to use, and change `kwargs`, for the ways that httpx2 isn't like the others:
        it adds a slash to the base URL when the path is empty (as for GraphQL), `params` replace a
        query that the URL has already, and an encoded body is `content`, not `data`.
        """
        if "data" in kwargs:
            kwargs["content"] = kwargs.pop("data")
        if not url:
            return str(self.client_options.get("base_url") or "")
        if "?" in url and kwargs.get("params"):
            return str(httpx2.URL(url).copy_merge_params(kwargs.pop("params")))
        return url

    def send_sync_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        """Send a synchronous HTTP request using httpx2.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: URL to request
            **kwargs: Additional request parameters (headers, params, json, etc.)

        Returns:
            A generic clientele.http.Response object
        """
        client = self.build_client()
        url = self._adapt_request(url, kwargs)
        httpx_response = client.request(method, url, **kwargs)
        return self.convert_to_response(httpx_response)

    async def send_async_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        """Send an asynchronous HTTP request using httpx2.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: URL to request
            **kwargs: Additional request parameters (headers, params, json, etc.)

        Returns:
            A generic clientele.http.Response object
        """
        client = self.build_async_client()
        url = self._adapt_request(url, kwargs)
        httpx_response = await client.request(method, url, **kwargs)
        return self.convert_to_response(httpx_response)

    def close(self) -> None:
        """Close the synchronous httpx client."""
        if self._sync_client is not None:
            self._sync_client.close()
            self._sync_client = None

    async def aclose(self) -> None:
        """Asynchronously close the async httpx client."""
        if self._async_client is not None:
            await self._async_client.aclose()
            self._async_client = None

    @contextlib.contextmanager
    def open_sync_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | backends.Unset = backends.UNSET,
        **kwargs: typing.Any,
    ) -> typing.Generator[backends.StreamResponse, None, None]:
        """Open a synchronous streaming request with httpx2.Client.stream()."""
        client = self.build_client()
        if read_timeout is not backends.UNSET:
            kwargs["timeout"] = _with_read_timeout(client.timeout, read_timeout)
        url = self._adapt_request(url, kwargs)
        with client.stream(method, url, **kwargs) as httpx_response:
            yield backends.StreamResponse(
                status_code=httpx_response.status_code,
                headers=dict(httpx_response.headers),
                request_method=httpx_response.request.method,
                request_url=str(httpx_response.request.url),
                chunks=httpx_response.iter_bytes(),
            )

    @contextlib.asynccontextmanager
    async def open_async_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | backends.Unset = backends.UNSET,
        **kwargs: typing.Any,
    ) -> typing.AsyncGenerator[backends.AsyncStreamResponse, None]:
        """Open an asynchronous streaming request with httpx2.AsyncClient.stream()."""
        client = self.build_async_client()
        if read_timeout is not backends.UNSET:
            kwargs["timeout"] = _with_read_timeout(client.timeout, read_timeout)
        url = self._adapt_request(url, kwargs)
        async with client.stream(method, url, **kwargs) as httpx_response:
            yield backends.AsyncStreamResponse(
                status_code=httpx_response.status_code,
                headers=dict(httpx_response.headers),
                request_method=httpx_response.request.method,
                request_url=str(httpx_response.request.url),
                chunks=httpx_response.aiter_bytes(),
            )

    def is_timeout(self, error: Exception) -> bool:
        return isinstance(error, httpx2.TimeoutException)


def _with_read_timeout(timeout: httpx2.Timeout, read_timeout: float | None) -> httpx2.Timeout:
    return httpx2.Timeout(connect=timeout.connect, read=read_timeout, write=timeout.write, pool=timeout.pool)
