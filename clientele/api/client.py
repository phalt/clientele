from __future__ import annotations

import contextlib
import contextvars
import datetime
import enum
import functools
import inspect
import re
import time
import typing
import uuid
from urllib import parse

import pydantic
import pydantic_core

from clientele.api import config as api_config
from clientele.api import exceptions as api_exceptions
from clientele.api import request_context, stream, type_utils
from clientele.api import websocket as websocket_api
from clientele.http import backends as http_backends
from clientele.http import body as http_body
from clientele.http import httpx_backend, redact
from clientele.http import response as http_response

# Typing support for injected parameters
_P = typing.ParamSpec("_P")
_R = typing.TypeVar("_R")
_PATH_PARAM_PATTERN = re.compile(r"{([^{}]+)}")

_ISO_TYPES = (datetime.date, datetime.time, datetime.timedelta, uuid.UUID)


def _serialise_param(value: typing.Any) -> typing.Any:
    """
    Serialise date/time/duration/UUID values the way pydantic does in JSON (ISO 8601), so
    a `datetime` is sent as `2026-01-02T03:04:05Z` rather than `str()`'s
    `2026-01-02 03:04:05+00:00` and a `timedelta` as `P1D` rather than `1 day, 0:00:00`.
    An enum member is sent as its value, not as `str()`'s `Colour.RED`.
    Lists (repeated query params) are serialised item by item; other values are unchanged.
    """
    if isinstance(value, enum.Enum):
        return _serialise_param(value.value)
    if isinstance(value, _ISO_TYPES):
        return pydantic_core.to_jsonable_python(value)
    if isinstance(value, (list, tuple)):
        return [_serialise_param(v) for v in value]
    return value


def _serialise_query(query: dict[str, typing.Any] | None) -> dict[str, typing.Any] | None:
    """Serialise query values, and leave out the None ones so they don't add empty parameters to the URL."""
    if not query:
        return query
    return {k: _serialise_param(v) for k, v in query.items() if v is not None}


def _merge_headers(defaults: dict[str, str], override: dict[str, str] | None) -> dict[str, str]:
    """
    Add the headers of one request to the client's own. Names are matched in any case: if not, a request
    with `authorization` would send the client's `Authorization` too.
    """
    override = override or {}
    replaced = {name.lower() for name in override}
    return {**{name: value for name, value in defaults.items() if name.lower() not in replaced}, **override}


def _without_other_accept(headers: dict[str, str]) -> dict[str, str]:
    """Leave out an `Accept` for all requests, such as `application/json`, that doesn't allow server-sent events."""
    return {n: v for n, v in headers.items() if n.lower() != "accept" or "text/event-stream" in v.lower()}


def _loggable_body(data_payload: typing.Any) -> typing.Any:
    if isinstance(data_payload, http_body.EncodedBody):
        # A form can hold a password, and a file can be large
        return f"{len(data_payload.content)} bytes of {data_payload.content_type}"
    return redact.redact(data_payload)


# Sent for server-sent events, unless the user sets them. Compression can delay events until a block is full.
_SSE_HEADERS = {"Accept": "text/event-stream", "Accept-Encoding": "identity", "Cache-Control": "no-store"}

_JSON_OR_SSE = "application/json, text/event-stream"

# The configs set by `APIClient.using`, by client. One variable for all clients, because Python never frees a
# ContextVar that was made for one object.
_active_configs: contextvars.ContextVar[typing.Mapping[APIClient, api_config.BaseConfig]] = contextvars.ContextVar(
    "_active_configs", default={}
)

_INJECTED_PARAMS = frozenset({"result", "response"})


def public_signature(signature: inspect.Signature) -> inspect.Signature:
    """The signature that callers see: without the parameters clientele injects."""
    return signature.replace(parameters=[p for n, p in signature.parameters.items() if n not in _INJECTED_PARAMS])


class APIClient:
    """Clientele is a tool for building typed HTTP API clients with decorators.

    Supports common HTTP verbs (GET, POST, PUT, PATCH, DELETE) and works with
    both synchronous and ``async`` functions.

    Args:
        config: Optional BaseConfig instance for configuring the client.
        base_url: Optional base URL for the API. Required if config is not provided.

    Basic example:
    ```python
    from clientele import api
    from .schemas import Pokemon

    client = api.APIClient(base_url="https://pokeapi.co/api/v2/")

    @client.get("/pokemon/{id}")
    def get_pokemon_name(result: Pokemon, id: int) -> str:
        return result.name
    ```

    See https://phalt.github.io/clientele for full documentation.
    """

    def __init__(
        self,
        *,
        config: api_config.BaseConfig | None = None,
        base_url: str | None = None,
    ) -> None:
        if config is None:
            # Enforce base_url when no config is provided
            if base_url is None:
                raise ValueError("Must provide either 'config' or 'base_url'.")
        self.configure(
            config=config,
            base_url=base_url,
        )

    def configure(
        self,
        *,
        config: api_config.BaseConfig | None = None,
        base_url: str | None = None,
    ) -> None:
        """Reconfigure the API client with a new configuration."""

        if config:
            self._config = config
        elif base_url:
            self._config = api_config.get_default_config(base_url=base_url)

        self._ensure_http_backend(self._config)

    @property
    def config(self) -> api_config.BaseConfig:
        """The config for requests made here: the one set by `using`, or the client's own."""
        return _active_configs.get().get(self, self._config)

    @config.setter
    def config(self, config: api_config.BaseConfig) -> None:
        self._config = config

    @contextlib.contextmanager
    def using(self, config: api_config.BaseConfig) -> typing.Iterator[None]:
        """
        Use another config for the requests made inside a `with` block.

        ```python
        with client.using(party_a):
            get_user(user_id=1)
        ```

        Only the current thread or asyncio task, and the tasks that it starts in the block, use the config.
        Other clients are not changed. Use the same config object each time: it holds the open connections.
        """
        self._ensure_http_backend(config)
        token = _active_configs.set({**_active_configs.get(), self: config})
        try:
            yield
        finally:
            _active_configs.reset(token)

    @staticmethod
    def _ensure_http_backend(config: api_config.BaseConfig) -> None:
        if config.http_backend is None:
            config.http_backend = httpx_backend.HttpxHTTPBackend.from_config(config)

    def close(self) -> None:
        """Close the synchronous HTTP client."""
        if self.config.http_backend is not None:
            self.config.http_backend.close()

    async def aclose(self) -> None:
        """Close the asynchronous HTTP client."""
        if self.config.http_backend is not None:
            await self.config.http_backend.aclose()

    def request(
        self,
        method: str,
        path: str,
        *,
        response_map: typing.Mapping[int, type[typing.Any] | None],
        data: dict[str, typing.Any] | list[typing.Any] | pydantic.BaseModel | str | bytes | None = None,
        query: dict[str, typing.Any] | None = None,
        headers: dict[str, str] | None = None,
        content_type: str | None = None,
        **path_params: typing.Any,
    ) -> typing.Any:
        """
        Execute an HTTP request and hydrate the response according to the provided response_map.

        This method can be used for making requests without decorating a function.

        Args:
            method: HTTP method (GET, POST, etc.)
            path: URL path (appended to base_url)
            response_map: Mapping of status codes to response models
            data: Request body payload (for POST, PUT, etc.)
            query: Query parameters (optional)
            headers: Additional request headers (optional)
            content_type: How to encode the body: JSON by default, a form, or raw content (optional)
            **path_params: Path parameters to substitute in the URL path
        """
        url_path = self._substitute_path(path, path_params)
        data_payload = self._prepare_data_payload(data, content_type)
        response = self._send_request(
            method=method,
            url=url_path,
            query_params=_serialise_query(query),
            data_payload=data_payload,
            headers_override=headers,
            response_map=response_map,
        )
        return self._parse_response(
            response=response,
            annotation=inspect._empty,
            response_map=response_map,
        )

    async def arequest(
        self,
        method: str,
        path: str,
        *,
        response_map: typing.Mapping[int, type[typing.Any] | None],
        data: dict[str, typing.Any] | list[typing.Any] | pydantic.BaseModel | str | bytes | None = None,
        query: dict[str, typing.Any] | None = None,
        headers: dict[str, str] | None = None,
        content_type: str | None = None,
        **path_params: typing.Any,
    ) -> typing.Any:
        """
        Execute an async HTTP request and hydrate the response according to the provided response_map.

        This method can be used for making requests without decorating a function.

        Args:
            method: HTTP method (GET, POST, etc.)
            path: URL path (appended to base_url)
            response_map: Mapping of status codes to response models
            data: Request body payload (for POST, PUT, etc.)
            query: Query parameters (optional)
            headers: Additional request headers (optional)
            content_type: How to encode the body: JSON by default, a form, or raw content (optional)
            **path_params: Path parameters to substitute in the URL path
        """
        url_path = self._substitute_path(path, path_params)
        data_payload = self._prepare_data_payload(data, content_type)
        response = await self._send_request_async(
            method=method,
            url=url_path,
            query_params=_serialise_query(query),
            data_payload=data_payload,
            headers_override=headers,
            response_map=response_map,
        )
        return self._parse_response(
            response=response,
            annotation=inspect._empty,
            response_map=response_map,
        )

    def _prepare_data_payload(self, data: typing.Any, content_type: str | None = None) -> typing.Any:
        """
        Convert a request body, and everything inside it, to values that JSON can hold. A body with
        another content type is encoded here.
        """
        if content_type is not None and data is not None and not http_body.is_json(content_type):
            return http_body.encode(data, content_type, exclude_unset=self.config.request_body_exclude_unset)
        if isinstance(data, pydantic.BaseModel):
            return self._dump_body(data)
        if isinstance(data, dict):
            return {key: self._prepare_data_payload(value) for key, value in data.items()}
        if isinstance(data, (list, tuple)):
            return [self._prepare_data_payload(item) for item in data]
        return pydantic_core.to_jsonable_python(data)

    def _dump_body(self, model: pydantic.BaseModel) -> dict[str, typing.Any]:
        """Serialise a request body model. Fields left at their defaults are included unless
        `config.request_body_exclude_unset` is set."""
        return model.model_dump(mode="json", exclude_unset=self.config.request_body_exclude_unset)

    def get(
        self,
        path: str,
        *,
        response_map: typing.Mapping[int, type[typing.Any] | None] | None = None,
        response_parser: typing.Callable[[http_response.Response], typing.Any]
        | typing.Callable[[str], typing.Any]
        | typing.Callable[[stream.ServerSentEvent], typing.Any]
        | None = None,
        streaming_response: bool | stream.Lines | stream.SSE = False,
    ) -> typing.Callable[[typing.Callable[typing.Concatenate[typing.Any, _P], _R]], typing.Callable[_P, _R]]:
        return self._create_decorator(  # type: ignore[return-value]
            "GET",
            path,
            response_map=response_map,
            response_parser=response_parser,
            streaming_response=streaming_response,
        )

    def post(
        self,
        path: str,
        *,
        response_map: typing.Mapping[int, type[typing.Any] | None] | None = None,
        response_parser: typing.Callable[[http_response.Response], typing.Any]
        | typing.Callable[[str], typing.Any]
        | typing.Callable[[stream.ServerSentEvent], typing.Any]
        | None = None,
        streaming_response: bool | stream.Lines | stream.SSE = False,
        content_type: str | None = None,
    ) -> typing.Callable[[typing.Callable[typing.Concatenate[typing.Any, _P], _R]], typing.Callable[_P, _R]]:
        return self._create_decorator(  # type: ignore[return-value]
            "POST",
            path,
            response_map=response_map,
            response_parser=response_parser,
            streaming_response=streaming_response,
            content_type=content_type,
        )

    def put(
        self,
        path: str,
        *,
        response_map: typing.Mapping[int, type[typing.Any] | None] | None = None,
        response_parser: typing.Callable[[http_response.Response], typing.Any]
        | typing.Callable[[str], typing.Any]
        | typing.Callable[[stream.ServerSentEvent], typing.Any]
        | None = None,
        streaming_response: bool | stream.Lines | stream.SSE = False,
        content_type: str | None = None,
    ) -> typing.Callable[[typing.Callable[typing.Concatenate[typing.Any, _P], _R]], typing.Callable[_P, _R]]:
        return self._create_decorator(  # type: ignore[return-value]
            "PUT",
            path,
            response_map=response_map,
            response_parser=response_parser,
            streaming_response=streaming_response,
            content_type=content_type,
        )

    def patch(
        self,
        path: str,
        *,
        response_map: typing.Mapping[int, type[typing.Any] | None] | None = None,
        response_parser: typing.Callable[[http_response.Response], typing.Any]
        | typing.Callable[[str], typing.Any]
        | typing.Callable[[stream.ServerSentEvent], typing.Any]
        | None = None,
        streaming_response: bool | stream.Lines | stream.SSE = False,
        content_type: str | None = None,
    ) -> typing.Callable[[typing.Callable[typing.Concatenate[typing.Any, _P], _R]], typing.Callable[_P, _R]]:
        return self._create_decorator(  # type: ignore[return-value]
            "PATCH",
            path,
            response_map=response_map,
            response_parser=response_parser,
            streaming_response=streaming_response,
            content_type=content_type,
        )

    def delete(
        self,
        path: str,
        *,
        response_map: typing.Mapping[int, type[typing.Any] | None] | None = None,
        response_parser: typing.Callable[[http_response.Response], typing.Any]
        | typing.Callable[[str], typing.Any]
        | typing.Callable[[stream.ServerSentEvent], typing.Any]
        | None = None,
        streaming_response: bool | stream.Lines | stream.SSE = False,
        content_type: str | None = None,
    ) -> typing.Callable[[typing.Callable[typing.Concatenate[typing.Any, _P], _R]], typing.Callable[_P, _R]]:
        return self._create_decorator(  # type: ignore[return-value]
            "DELETE",
            path,
            response_map=response_map,
            response_parser=response_parser,
            streaming_response=streaming_response,
            content_type=content_type,
        )

    def websocket(
        self,
        path: str,
        *,
        subprotocols: typing.Sequence[str] = (),
        ignore_unknown: bool = False,
        max_message_size: int | None = 1024 * 1024,
        ping_interval: float | None = 20.0,
    ) -> typing.Callable[[typing.Callable[typing.Concatenate[typing.Any, _P], _R]], typing.Callable[_P, _R]]:
        """
        Open a WebSocket when the decorated function is called.

        The type of `result` says what is received and what is sent: `AsyncWebSocket[Received, Sent]` for an
        async function, and `WebSocket[Received, Sent]` for others.

        ```python
        @client.websocket("/rooms/{room}")
        async def join_room(result: AsyncWebSocket[Said, Say], room: str) -> AsyncWebSocket[Said, Say]:
            return result

        async with await join_room("general") as socket:
            await socket.send(Say(text="hi"))
            async for message in socket:
                print(message)
        ```

        Args:
            path: URL path (appended to base_url)
            subprotocols: The subprotocols to offer to the server, with the preferred one first
            ignore_unknown: Skip the messages that no member of the discriminated union accepts, except
                those with the tag "error". Other invalid messages still raise.
            max_message_size: The most bytes in one received message. None means no limit.
            ping_interval: Send a ping if nothing arrives for this number of seconds while you receive. If
                nothing arrives in the same time again, the connection is lost. None sends no pings.
        """
        if isinstance(subprotocols, str):
            raise TypeError("subprotocols must be a list of names, not a str.")
        options = websocket_api.Options(
            subprotocols=tuple(subprotocols), max_message_size=max_message_size, ping_interval=ping_interval
        )

        def decorator(func: typing.Any) -> typing.Any:
            context = request_context.build_websocket_context(path, func, options, ignore_unknown=ignore_unknown)

            if inspect.iscoroutinefunction(func):

                @functools.wraps(func)
                async def async_wrapper(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
                    prepared = self._prepare_call(context, args, kwargs)
                    http_backend, websocket_kwargs = self._prepare_websocket(prepared)
                    result = await websocket_api.open_async_websocket(
                        http_backend, prepared.url_path, **websocket_kwargs
                    )
                    return await self._call_with_async_result(prepared, result)

                setattr(async_wrapper, "__signature__", public_signature(context.signature))
                return async_wrapper

            @functools.wraps(func)
            def wrapper(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
                prepared = self._prepare_call(context, args, kwargs)
                http_backend, websocket_kwargs = self._prepare_websocket(prepared)
                result = websocket_api.open_sync_websocket(http_backend, prepared.url_path, **websocket_kwargs)
                return self._call_with_result(prepared, result)

            setattr(wrapper, "__signature__", public_signature(context.signature))
            return wrapper

        return decorator

    def _create_decorator(
        self,
        method: str,
        path: str,
        *,
        response_map: typing.Mapping[int, type[typing.Any] | None] | None = None,
        response_parser: typing.Callable[[http_response.Response], typing.Any]
        | typing.Callable[[str], typing.Any]
        | typing.Callable[[stream.ServerSentEvent], typing.Any]
        | None = None,
        streaming_response: bool | stream.Lines | stream.SSE = False,
        content_type: str | None = None,
    ) -> typing.Callable[[typing.Any], typing.Any]:
        def decorator(func: typing.Any) -> typing.Any:
            context = request_context.build_request_context(
                method,
                path,
                func,
                response_map=response_map,
                response_parser=response_parser,
                streaming=streaming_response,
                content_type=content_type,
            )

            # Build a public signature (without injected params) for IDE support
            # and runtime tools like the cache key generator. The full signature
            # is stored on context for internal injection in _finalise_call.
            public_sig = public_signature(context.signature)

            if inspect.iscoroutinefunction(func):

                @functools.wraps(func)
                async def async_wrapper(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
                    if streaming_response:
                        return await self._execute_async_stream(context, args, kwargs)
                    return await self._execute_async(context, args, kwargs)

                setattr(async_wrapper, "__signature__", public_sig)
                return async_wrapper

            @functools.wraps(func)
            def wrapper(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
                if streaming_response:
                    return self._execute_sync_stream(context, args, kwargs)
                return self._execute_sync(context, args, kwargs)

            setattr(wrapper, "__signature__", public_sig)
            return wrapper

        return decorator

    def _prepare_call(
        self, context: request_context.RequestContext, args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
    ) -> request_context.PreparedCall:
        """
        Parse function arguments into an HTTP request specification.

        Binds arguments to the function signature, extracts path parameters,
        query parameters, request body, and headers. Returns a _PreparedCall
        with all necessary data for executing the HTTP request.
        """
        kwargs_copy = dict(kwargs)
        # Extract reserved keywords that control request behavior
        query_override = kwargs_copy.pop("query", None) if "query" not in context.signature.parameters else None
        headers_override = kwargs_copy.pop("headers", None) if "headers" not in context.signature.parameters else None

        recognized_kwargs = {k: v for k, v in kwargs_copy.items() if k in context.signature.parameters}
        extra_kwargs = {k: v for k, v in kwargs_copy.items() if k not in context.signature.parameters}

        # Bind against the public signature (injected params removed) so that
        # positional args from callers map to the correct parameters. The full
        # signature is kept on context for injection in _finalise_call.
        bound_arguments = public_signature(context.signature).bind_partial(*args, **recognized_kwargs)
        bound_arguments.apply_defaults()
        call_arguments = bound_arguments.arguments
        # Note: extra_kwargs are NOT added to call_arguments - they're for query params only

        request_arguments = dict(call_arguments)
        request_arguments.pop("self", None)
        request_arguments.pop("result", None)
        request_arguments.pop("response", None)

        path_params: dict[str, typing.Any] = {}
        for name in _PATH_PARAM_PATTERN.findall(context.path_template):
            # Check request_arguments first, then fall back to extra_kwargs
            if name in request_arguments:
                path_params[name] = request_arguments.pop(name)
            elif name in extra_kwargs:
                # For endpoints without explicit signatures, path params come from extra_kwargs
                path_params[name] = extra_kwargs.pop(name)
            else:
                raise ValueError(f"Missing path parameter '{name}' for path '{context.path_template}'")

        # Build query params
        # If query was explicitly passed and not in signature, use it as override
        if query_override is not None:
            query_params = query_override
        # If query is in the signature, use its value from request_arguments
        elif "query" in request_arguments:
            query_params = request_arguments.pop("query")
        # Otherwise, use remaining arguments plus extra kwargs
        else:
            query_params = {k: v for k, v in request_arguments.items() if k != "data"}
            query_params.update(extra_kwargs)
            if context.query_alias_map:
                query_params = {context.query_alias_map.get(k, k): v for k, v in query_params.items()}

        query_params = _serialise_query(query_params)

        data_payload: typing.Any = None
        if context.method in {"POST", "PUT", "PATCH", "DELETE"}:
            # Fetch 'data' payload for methods that support a body
            data_param = context.signature.parameters.get("data")
            data_annotation = context.type_hints.get("data", data_param.annotation if data_param else inspect._empty)

            # Check if data is in call_arguments or extra_kwargs (for endpoints without explicit signatures)
            if "data" in call_arguments:
                data_payload = self._prepare_body(call_arguments, data_param, data_annotation, context.content_type)
            elif "data" in extra_kwargs:
                # For endpoints without explicit signatures, data comes from extra_kwargs
                temp_args = {"data": extra_kwargs.pop("data")}
                # Create a minimal data parameter if none exists
                if data_param is None:
                    data_param = inspect.Parameter("data", inspect.Parameter.KEYWORD_ONLY)
                data_payload = self._prepare_body(temp_args, data_param, data_annotation, context.content_type)
            else:
                data_payload = self._prepare_body(call_arguments, data_param, data_annotation, context.content_type)

        url_path = self._substitute_path(context.path_template, path_params)
        result_annotation = context.type_hints.get("result", inspect._empty)

        return request_context.PreparedCall(
            context=context,
            bound_arguments=bound_arguments,
            call_arguments=call_arguments,
            url_path=url_path,
            query_params=query_params,
            data_payload=data_payload,
            headers_override=headers_override,
            result_annotation=result_annotation,
        )

    def _execute_sync(
        self, context: request_context.RequestContext, args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
    ) -> typing.Any:
        prepared = self._prepare_call(context, args, kwargs)
        response = self._send_request(
            method=context.method,
            url=prepared.url_path,
            query_params=prepared.query_params,
            data_payload=prepared.data_payload,
            headers_override=prepared.headers_override,
            response_map=context.response_map,
        )
        result = self._finalise_call(prepared=prepared, response=response)
        return result

    async def _execute_async(
        self, context: request_context.RequestContext, args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
    ) -> typing.Any:
        prepared = self._prepare_call(context, args, kwargs)
        response = await self._send_request_async(
            method=context.method,
            url=prepared.url_path,
            query_params=prepared.query_params,
            data_payload=prepared.data_payload,
            headers_override=prepared.headers_override,
            response_map=context.response_map,
        )
        result = self._finalise_call(prepared=prepared, response=response)
        return await result

    async def _execute_async_stream(
        self, context: request_context.RequestContext, args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
    ) -> typing.Any:
        """Execute an async streaming request. The request is sent, and its status checked, before this returns."""
        prepared = self._prepare_call(context, args, kwargs)
        http_backend, stream_kwargs = self._prepare_stream(prepared)
        result = await stream.open_async_stream(http_backend, context.method, prepared.url_path, **stream_kwargs)
        return await self._call_with_async_result(prepared, result)

    @staticmethod
    async def _call_with_async_result(
        prepared: request_context.PreparedCall,
        result: stream.AsyncStream[typing.Any] | websocket_api.AsyncWebSocket[typing.Any, typing.Any],
    ) -> typing.Any:
        """Call the decorated function with an open stream or WebSocket."""
        prepared.call_arguments["result"] = result
        try:
            returned = prepared.context.func(**prepared.call_arguments)
            if inspect.isawaitable(returned):
                returned = await returned
        except BaseException:
            # The caller never gets the result, so nobody else can close it.
            await result.aclose()
            raise
        return returned

    def _execute_sync_stream(
        self, context: request_context.RequestContext, args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
    ) -> typing.Any:
        """Execute a sync streaming request. The request is sent, and its status checked, before this returns."""
        prepared = self._prepare_call(context, args, kwargs)
        http_backend, stream_kwargs = self._prepare_stream(prepared)
        result = stream.open_sync_stream(http_backend, context.method, prepared.url_path, **stream_kwargs)
        return self._call_with_result(prepared, result)

    @staticmethod
    def _call_with_result(
        prepared: request_context.PreparedCall,
        result: stream.Stream[typing.Any] | websocket_api.WebSocket[typing.Any, typing.Any],
    ) -> typing.Any:
        """Call the decorated function with an open stream or WebSocket."""
        prepared.call_arguments["result"] = result
        try:
            return prepared.context.func(**prepared.call_arguments)
        except BaseException:
            # The caller never gets the result, so nobody else can close it.
            result.close()
            raise

    def _prepare_websocket(
        self, prepared: request_context.PreparedCall
    ) -> tuple[http_backends.HTTPBackend, dict[str, typing.Any]]:
        """The HTTP backend and the arguments to open a WebSocket with."""
        if self.config.http_backend is None:
            raise RuntimeError("HTTP backend is not configured.")
        if self.config.logger is not None:
            self.config.logger.debug(f"WebSocket Request: {prepared.url_path}")
        return self.config.http_backend, {
            "params": prepared.query_params,
            "headers": _merge_headers(self.config.headers, prepared.headers_override),
            "options": prepared.context.websocket_options,
            "codec": prepared.context.websocket_codec,
            "to_jsonable": self._prepare_data_payload,
            "logger": self.config.logger,
        }

    def _prepare_stream(
        self, prepared: request_context.PreparedCall
    ) -> tuple[http_backends.HTTPBackend, dict[str, typing.Any]]:
        """The HTTP backend and the arguments to open a stream with."""
        if self.config.http_backend is None:
            raise RuntimeError("HTTP backend is not configured.")
        context = prepared.context
        config_headers = self.config.headers
        if context.sse is not None:
            sse_headers = {**_SSE_HEADERS, "Accept": _JSON_OR_SSE} if context.sse.allow_json else _SSE_HEADERS
            config_headers = _merge_headers(sse_headers, _without_other_accept(config_headers))
        headers = _merge_headers(config_headers, prepared.headers_override)
        stream_kwargs: dict[str, typing.Any] = {
            "params": prepared.query_params,
            "headers": headers,
            "new_parser": context.stream_parser,
            "sse": context.sse,
            "logger": self.config.logger,
        }
        self._add_body(stream_kwargs, prepared.data_payload)
        if self.config.logger is not None:
            self.config.logger.debug(f"HTTP Streaming Request: {context.method} {prepared.url_path}")
        return self.config.http_backend, stream_kwargs

    def _prepare_body(
        self,
        call_arguments: dict[str, typing.Any],
        data_param: inspect.Parameter | None,
        data_annotation: typing.Any,
        content_type: str | None = None,
    ) -> typing.Any:
        if data_param is None:
            return None

        payload = call_arguments.get("data")
        if payload is None:
            return None

        if isinstance(payload, pydantic.BaseModel):
            pass
        elif type_utils.is_pydantic_model(data_annotation):
            payload = data_annotation.model_validate(payload)
        elif type_utils.is_typeddict(data_annotation) and not isinstance(payload, dict):
            raise TypeError(f"Expected dict for TypedDict {data_annotation.__name__}, got {type(payload).__name__}")

        return self._prepare_data_payload(payload, content_type)

    @staticmethod
    def _add_body(request_kwargs: dict[str, typing.Any], data_payload: typing.Any) -> None:
        """Add a prepared body to the arguments of an HTTP backend."""
        if isinstance(data_payload, http_body.EncodedBody):
            headers = {k: v for k, v in request_kwargs["headers"].items() if k.lower() != "content-type"}
            request_kwargs["headers"] = {**headers, "Content-Type": data_payload.content_type}
            request_kwargs["data"] = data_payload.content
        elif data_payload is not None:
            request_kwargs["json"] = data_payload

    def _send_request(
        self,
        *,
        method: str,
        url: str,
        query_params: dict[str, typing.Any] | None,
        data_payload: typing.Any,
        headers_override: dict[str, str] | None,
        response_map: typing.Mapping[int, type[typing.Any] | None] | None = None,
    ) -> http_response.Response:
        headers = _merge_headers(self.config.headers, headers_override)

        request_kwargs: dict[str, typing.Any] = {"params": query_params, "headers": headers}
        self._add_body(request_kwargs, data_payload)

        if self.config.http_backend is None:
            raise RuntimeError("HTTP backend is not configured.")

        if self.config.logger:
            self.config.logger.debug(f"HTTP Request: {method} {url}")
            self.config.logger.debug(f"Request Query Params: {redact.redact(query_params)}")
            self.config.logger.debug(f"Request Payload: {_loggable_body(data_payload)}")
            self.config.logger.debug(f"Request Headers: {redact.redact(headers)}")

        start_time = time.perf_counter()
        response = self.config.http_backend.send_sync_request(method, url, **request_kwargs)
        elapsed_time = time.perf_counter() - start_time

        if self.config.logger:
            self.config.logger.debug(f"HTTP Response: {method} {url} -> {response.status_code} ({elapsed_time:.3f}s)")
            self.config.logger.debug(f"Response Content: {response.text}")
            self.config.logger.debug(f"Response Headers: {redact.redact(response.headers)}")

        # Only raise for status if we don't have a response_map
        # If we have a response_map, we want to handle error responses
        if response_map is None:
            response.raise_for_status()
        return response

    async def _send_request_async(
        self,
        *,
        method: str,
        url: str,
        query_params: dict[str, typing.Any] | None,
        data_payload: typing.Any,
        headers_override: dict[str, str] | None,
        response_map: typing.Mapping[int, type[typing.Any] | None] | None = None,
    ) -> http_response.Response:
        headers = _merge_headers(self.config.headers, headers_override)

        request_kwargs: dict[str, typing.Any] = {"params": query_params, "headers": headers}
        self._add_body(request_kwargs, data_payload)

        if self.config.http_backend is None:
            raise RuntimeError("HTTP backend is not configured.")

        if self.config.logger is not None:
            self.config.logger.debug(f"HTTP Request: {method} {url}")

        start_time = time.perf_counter()
        response = await self.config.http_backend.send_async_request(method, url, **request_kwargs)
        elapsed_time = time.perf_counter() - start_time

        if self.config.logger:
            self.config.logger.debug(
                f"HTTP Response: {method} {url} -> {response.status_code} ({elapsed_time:.3f}s)\n"
                f"Content: {response.text}"
            )

        # Only raise for status if we don't have a response_map
        # If we have a response_map, we want to handle error responses
        if response_map is None:
            response.raise_for_status()
        return response

    def _finalise_call(
        self,
        prepared: request_context.PreparedCall,
        response: http_response.Response,
    ) -> typing.Any:
        parsed_result = self._parse_response(
            response=response,
            annotation=prepared.result_annotation,
            response_map=prepared.context.response_map,
            response_parser=prepared.context.response_parser,
        )

        # Update call_arguments with injected values from parsed_result and response
        if "result" in prepared.context.signature.parameters:
            prepared.call_arguments["result"] = parsed_result
        if "response" in prepared.context.signature.parameters:
            prepared.call_arguments["response"] = response

        # Call the function with all arguments including injected ones
        return prepared.context.func(**prepared.call_arguments)

    def _parse_response(
        self,
        response: http_response.Response,
        annotation: typing.Any,
        response_map: typing.Mapping[int, type[typing.Any] | None] | None = None,
        response_parser: typing.Callable[[http_response.Response], typing.Any]
        | typing.Callable[[str], typing.Any]
        | typing.Callable[[stream.ServerSentEvent], typing.Any]
        | None = None,
    ) -> typing.Any:
        # Extract payload from response
        payload: typing.Any
        if not response.content:
            payload = None
        else:
            # Default to JSON for API responses
            # (backends differ in the case of the header names they return)
            headers = {name.lower(): value for name, value in response.headers.items()}
            content_type = headers.get("content-type", "").lower()
            if "json" in content_type or not content_type:
                # JSON content or no content-type specified - assume JSON
                try:
                    payload = response.json()
                except (ValueError, TypeError):
                    # Not valid JSON - fallback to text
                    payload = response.text
            else:
                # Explicit non-JSON content type
                payload = response.text

        if response_parser is not None:
            # Non-streaming parsers accept Response; streaming parsers accept str.
            # The union type is intentional: callers pass the appropriate type at runtime.
            return typing.cast(typing.Callable[[typing.Any], typing.Any], response_parser)(response)

        # If response_map is provided, use it to determine the response model
        if response_map is not None:
            status_code = response.status_code
            if status_code not in response_map:
                expected_codes = ", ".join(map(str, response_map.keys()))
                raise api_exceptions.APIException(
                    response=response,
                    reason=f"Unexpected status code {status_code}. Expected one of: {expected_codes}",
                )
            # Get the model for this status code and validate
            model_class = response_map[status_code]
            # None marks a no-content status code (e.g. 204): return None without validating
            if model_class is None or payload is None:
                return None
            if type_utils.is_pydantic_model(model_class):
                return type_utils.validate_model(model_class, payload)
            elif type_utils.is_typeddict(model_class):
                return type_utils.validate_typeddict(model_class, payload)
            else:
                # Use TypeAdapter for complex types like list[Model], dict, etc.
                adapter = pydantic.TypeAdapter(model_class)
                return adapter.validate_python(payload)

        # Standard parsing logic when no response_map
        if annotation is inspect._empty:
            return payload

        if payload is None:
            return None

        if type_utils.is_pydantic_model(annotation):
            return type_utils.validate_model(annotation, payload)

        if type_utils.is_typeddict(annotation):
            return type_utils.validate_typeddict(annotation, payload)

        adapter = pydantic.TypeAdapter(annotation)
        return adapter.validate_python(payload)

    def _substitute_path(self, path_template: str, values: dict[str, typing.Any]) -> str:
        def replacer(match: re.Match[str]) -> str:
            key = match.group(1)
            value = _serialise_param(values.get(key))
            if isinstance(value, bool):
                value = "true" if value else "false"
            return parse.quote(str(value), safe="")

        path = _PATH_PARAM_PATTERN.sub(replacer, path_template)
        # Escaping doesn't change `.` and `..`, and HTTP libraries and servers remove them from a path: an id
        # of `..` in `/users/{id}/keys` would call `/keys`. The values have no slash left, so segments match.
        for template, segment in zip(path_template.split("/"), path.split("/")):
            if segment != template and segment.partition("?")[0] in (".", ".."):
                raise ValueError(f"A path parameter can't make the path segment '{segment}' in '{path_template}'")
        return path
