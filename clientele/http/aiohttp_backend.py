from __future__ import annotations

import contextlib
import os
import ssl
import typing

try:
    import aiohttp as aiohttp_lib
except ImportError as exc:
    raise ImportError(
        "The AiohttpHTTPBackend requires the 'aiohttp' library. Install it with: pip install aiohttp"
    ) from exc

from clientele.http import backends, response


class AiohttpHTTPBackend(backends.HTTPBackend):
    """Asynchronous-only HTTP backend using the aiohttp library.

    Sync methods (build_client, send_sync_request, open_sync_stream) raise
    NotImplementedError. Use HttpxHTTPBackend for sync support.

    Args:
        base_url: Base URL prepended to all relative request paths.
        headers: Default headers applied to every request.
        timeout: Request timeout in seconds. None means no timeout. Applies to the whole
            request, except for streams, where it limits connecting and the wait for each read.
        follow_redirects: Whether to follow HTTP redirects.
        verify: SSL certificate verification. True, False, or path to CA bundle.
        persist_cookies: Whether to store the cookies of responses and send them with later requests.
    """

    _async_client: aiohttp_lib.ClientSession | None = None

    def __init__(
        self,
        base_url: str = "",
        headers: dict[str, str] | None = None,
        timeout: float | None = 5.0,
        follow_redirects: bool = False,
        verify: bool | str = True,
        persist_cookies: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = headers or {}
        self.aiohttp_timeout = (
            aiohttp_lib.ClientTimeout(total=timeout) if timeout is not None else aiohttp_lib.ClientTimeout(total=None)
        )
        # A stream can run indefinitely, so it gets no total limit: the timeout applies to
        # connecting and to each socket read instead, failing only when the server goes quiet
        # for that long. connect also covers waiting for a pooled connection, as httpx2's does.
        self.stream_timeout = aiohttp_lib.ClientTimeout(total=None, connect=timeout, sock_read=timeout)
        self.follow_redirects = follow_redirects
        self.persist_cookies = persist_cookies
        self._ssl = _ssl_option(backends.verify_option(verify))

    @classmethod
    def from_config(cls, config: typing.Any) -> "AiohttpHTTPBackend":
        return cls(
            base_url=config.base_url,
            headers=config.headers,
            timeout=config.timeout,
            follow_redirects=config.follow_redirects,
            verify=config.verify,
            persist_cookies=config.persist_cookies,
        )

    def _full_url(self, url: str) -> str:
        return backends.join_url(self.base_url, url)

    def build_client(self) -> typing.Any:
        raise NotImplementedError("AiohttpHTTPBackend does not support sync requests. Use HttpxHTTPBackend instead.")

    def build_async_client(self) -> aiohttp_lib.ClientSession:
        if not self._async_client or self._async_client.closed:
            # None gives the session a jar of its own.
            cookie_jar = None if self.persist_cookies else aiohttp_lib.DummyCookieJar()
            self._async_client = aiohttp_lib.ClientSession(headers=self.headers, cookie_jar=cookie_jar)
        return self._async_client

    @staticmethod
    def convert_to_response(native_response: typing.Any) -> response.Response:
        # Body must be pre-read via await resp.read() before calling this
        content: bytes = native_response._body or b""
        text = backends.decode_body(content, native_response.get_encoding())
        return response.Response(
            status_code=native_response.status,
            headers=dict(native_response.headers),
            content=content,
            text=text,
            request_method=native_response.method.upper(),
            request_url=str(native_response.url),
        )

    def send_sync_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        raise NotImplementedError("AiohttpHTTPBackend does not support sync requests. Use HttpxHTTPBackend instead.")

    async def send_async_request(
        self,
        method: str,
        url: str,
        **kwargs: typing.Any,
    ) -> response.Response:
        session = self.build_async_client()
        kwargs["params"] = backends.plain_params(kwargs.get("params"))
        async with session.request(
            method,
            self._full_url(url),
            timeout=self.aiohttp_timeout,
            allow_redirects=self.follow_redirects,
            ssl=self._ssl,
            **kwargs,
        ) as resp:
            await resp.read()
            return self.convert_to_response(resp)

    def open_sync_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | backends.Unset = backends.UNSET,
        **kwargs: typing.Any,
    ) -> typing.ContextManager[backends.StreamResponse]:
        raise NotImplementedError("AiohttpHTTPBackend does not support sync requests. Use HttpxHTTPBackend instead.")

    @contextlib.asynccontextmanager
    async def open_async_stream(
        self,
        method: str,
        url: str,
        *,
        read_timeout: float | None | backends.Unset = backends.UNSET,
        **kwargs: typing.Any,
    ) -> typing.AsyncGenerator[backends.AsyncStreamResponse, None]:
        session = self.build_async_client()
        timeout = self.stream_timeout
        if read_timeout is not backends.UNSET:
            timeout = aiohttp_lib.ClientTimeout(total=None, connect=timeout.connect, sock_read=read_timeout)
        kwargs["params"] = backends.plain_params(kwargs.get("params"))
        async with session.request(
            method,
            self._full_url(url),
            timeout=timeout,
            allow_redirects=self.follow_redirects,
            ssl=self._ssl,
            **kwargs,
        ) as resp:
            yield backends.AsyncStreamResponse(
                status_code=resp.status,
                headers=dict(resp.headers),
                request_method=resp.method.upper(),
                request_url=str(resp.url),
                # iter_any yields whatever has been received, without waiting for a full buffer.
                chunks=resp.content.iter_any(),
            )

    def close(self) -> None:
        pass

    async def aclose(self) -> None:
        if self._async_client and not self._async_client.closed:
            await self._async_client.close()
            self._async_client = None


def _ssl_option(verify: bool | str) -> ssl.SSLContext | bool:
    """Convert `verify` to aiohttp's `ssl` argument."""
    if isinstance(verify, str):
        if os.path.isdir(verify):
            return ssl.create_default_context(capath=verify)
        return ssl.create_default_context(cafile=verify)
    # None, not True, although aiohttp's types ask for True: aiohttp 3.9.0, which we allow,
    # reads True as "don't verify".
    return typing.cast(bool, None if verify else False)
