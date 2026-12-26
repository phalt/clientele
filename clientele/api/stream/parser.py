"""Turn the bytes of a stream into items of the type in the function's annotation."""

from __future__ import annotations

import inspect
import json
import typing

import pydantic

from clientele.api import type_utils
from clientele.api.stream import _sse_decoder, errors, lines, stream
from clientele.api.stream import sse as sse_types
from clientele.http import backends
from clientele.http import response as http_response

ResponseParser = typing.Callable[[typing.Any], typing.Any]
"""Takes a line, or a ServerSentEvent in SSE mode. It skips the item if it returns None."""

_SKIP: typing.Any = object()


def parser_factory(
    item_type: typing.Any, response_parser: ResponseParser | None, mode: lines.Lines | sse_types.SSE
) -> stream.ParserFactory:
    """
    Work out how to parse a stream, once per decorated function. Each stream then gets its own parser.

    Raises:
        TypeError: If the item type can't be used with these settings.
    """
    if isinstance(mode, lines.Lines):
        convert_line = _skip_none(response_parser) if response_parser else line_converter(item_type)
        max_line_size = mode.max_line_size
        return lambda response, _last_event_id: _LineParser(convert_line, max_line_size, response)
    sse = mode
    if response_parser is not None:
        if sse.ignore_unknown:
            raise TypeError(
                "SSE(ignore_unknown=True) can't be used with a response_parser. Return None to skip an event."
            )
        convert_event: _EventConverter = _skip_none(response_parser)
    else:
        convert_event = _event_converter(item_type, ignore_unknown=sse.ignore_unknown)

    def new_parser(response: http_response.Response, last_event_id: str) -> stream.BodyParser[typing.Any]:
        content_type = backends.Headers(response.headers).get("content-type", "")
        if sse.allow_json and not sse_types.is_event_stream(content_type):
            return _JSONParser(convert_event, sse.max_event_size, response, last_event_id)
        return _EventParser(convert_event, sse, response, last_event_id)

    return new_parser


def _skip_none(response_parser: ResponseParser) -> ResponseParser:
    def convert(content: typing.Any) -> typing.Any:
        item = response_parser(content)
        return _SKIP if item is None else item

    return convert


class _LineParser:
    """Implements stream.BodyParser for a stream of lines, such as JSONL."""

    finished = False
    last_event_id = ""
    reconnection_time = None

    def __init__(
        self,
        convert: typing.Callable[[str], typing.Any],
        max_line_size: int | None,
        response: http_response.Response,
    ) -> None:
        self._convert = convert
        self._response = response
        self._decoder = lines.LineDecoder(max_line_size)

    def feed(self, chunk: bytes) -> typing.Iterator[typing.Any]:
        return self._items(self._decoder.decode(chunk))

    def end(self) -> typing.Iterator[typing.Any]:
        return self._items(self._decoder.flush())

    def _items(self, completed: typing.Iterator[str]) -> typing.Iterator[typing.Any]:
        while (line := self._next_line(completed)) is not None:
            if (item := self._convert(line)) is not _SKIP:
                yield item

    def _next_line(self, completed: typing.Iterator[str]) -> str | None:
        try:
            return next(completed, None)
        except lines.LineSizeError as error:
            raise errors.LineTooLarge(self._response, str(error)) from error


_EventConverter = typing.Callable[[sse_types.ServerSentEvent], typing.Any]


class _EventParser:
    """Implements stream.BodyParser for server-sent events."""

    def __init__(
        self, convert: _EventConverter, sse: sse_types.SSE, response: http_response.Response, last_event_id: str
    ) -> None:
        self._convert = convert
        self._sentinel = sse.sentinel
        self._response = response
        self._decoder = _sse_decoder.SSEDecoder(sse.max_event_size, last_event_id)
        self.finished = False

    @property
    def last_event_id(self) -> str:
        return self._decoder.last_event_id

    @property
    def reconnection_time(self) -> int | None:
        return self._decoder.reconnection_time

    def feed(self, chunk: bytes) -> typing.Iterator[typing.Any]:
        events = self._decoder.decode(chunk)
        while (event := self._next_event(events)) is not None:
            if event.data == self._sentinel:
                self.finished = True
                return
            if (item := _convert_event(self._convert, event, self._response, f"Event {event.event!r}")) is not _SKIP:
                yield item

    def _next_event(self, events: typing.Iterator[sse_types.ServerSentEvent]) -> sse_types.ServerSentEvent | None:
        try:
            return next(events, None)
        except _sse_decoder.EventSizeError as error:
            raise errors.EventTooLarge(self._response, str(error)) from error

    def end(self) -> typing.Iterator[typing.Any]:
        if self._sentinel is None:
            return iter(())
        # Some servers close the connection without the blank line after the sentinel.
        self.finished = self._decoder.incomplete_data == self._sentinel
        if not self.finished:
            where = "inside an event" if self._decoder.in_event else "after an event"
            raise errors.StreamIncomplete(
                self._response, f"The stream ended {where}, before the sentinel {self._sentinel!r}"
            )
        return iter(())


class _JSONParser:
    """Implements stream.BodyParser for a JSON response, which is read as the data of one event."""

    reconnection_time = None

    def __init__(
        self, convert: _EventConverter, max_size: int | None, response: http_response.Response, last_event_id: str
    ) -> None:
        self.finished = False
        self.last_event_id = last_event_id
        self._convert = convert
        self._max_size = max_size
        self._response = response
        self._body = bytearray()

    def feed(self, chunk: bytes) -> typing.Iterator[typing.Any]:
        self._body += chunk
        if self._max_size is not None and len(self._body) > self._max_size:
            raise errors.EventTooLarge(
                self._response,
                f"The JSON response is larger than max_event_size ({self._max_size} bytes). "
                "Set a higher max_event_size, or None for no limit.",
            )
        return iter(())

    def end(self) -> typing.Iterator[typing.Any]:
        self.finished = True
        return self._item()

    def _item(self) -> typing.Iterator[typing.Any]:
        if not self._body and self._response.status_code == 202:
            return
        event = sse_types.ServerSentEvent(data=self._body.decode("utf-8-sig", errors="replace"))
        if (item := _convert_event(self._convert, event, self._response, "The JSON response")) is not _SKIP:
            yield item


def _convert_event(
    convert: _EventConverter, event: sse_types.ServerSentEvent, response: http_response.Response, name: str
) -> typing.Any:
    try:
        return convert(event)
    except _InvalidEvent as error:
        raise errors.StreamValidationError(
            response, f"{name} does not match the item type of the stream", event
        ) from error.validation_error


class _InvalidEvent(Exception):
    """Carries a validation error out of a converter, so errors from a response_parser are not mistaken for one."""

    def __init__(self, validation_error: pydantic.ValidationError) -> None:
        self.validation_error = validation_error


def _event_converter(item_type: typing.Any, *, ignore_unknown: bool) -> _EventConverter:
    members = type_utils.union_members(item_type)
    envelopes = [m for m in members if inspect.isclass(m) and issubclass(m, sse_types.SSEEvent)]
    if envelopes and len(envelopes) < len(members) or (len(members) > 1 and sse_types.ServerSentEvent in members):
        raise TypeError(
            f"{item_type} mixes events with other types. "
            "Use subclasses of SSEEvent only, or only types for the data of the event."
        )
    if members in ([str], [sse_types.ServerSentEvent]):
        if ignore_unknown:
            raise _not_discriminated(item_type)
        return (lambda event: event.data) if members == [str] else (lambda event: event)

    adapter = pydantic.TypeAdapter(item_type)
    if ignore_unknown and not _is_discriminated(adapter):
        raise _not_discriminated(item_type)

    def convert(event: sse_types.ServerSentEvent) -> typing.Any:
        try:
            if envelopes:
                return adapter.validate_python(
                    {"event": event.event, "data": event.data, "id": event.id, "retry": event.retry}
                )
            return adapter.validate_json(event.data)
        except pydantic.ValidationError as error:
            if ignore_unknown and _is_unknown(event, error):
                return _SKIP
            raise _InvalidEvent(error)

    return convert


def _not_discriminated(item_type: typing.Any) -> TypeError:
    return TypeError(
        f"SSE(ignore_unknown=True) needs a discriminated union, such as "
        f"Annotated[A | B, Field(discriminator='type')], but the item type is {item_type}."
    )


def _is_discriminated(adapter: pydantic.TypeAdapter[typing.Any]) -> bool:
    """True if the item itself is a discriminated union, not only something inside it."""
    schema: typing.Any = adapter.core_schema
    definitions = {}
    while True:
        if schema["type"] == "definitions":
            definitions.update({definition["ref"]: definition for definition in schema["definitions"]})
            schema = schema["schema"]
        elif schema["type"] == "definition-ref":
            schema = definitions[schema["schema_ref"]]
        else:
            return schema["type"] == "tagged-union"


def _is_unknown(event: sse_types.ServerSentEvent, error: pydantic.ValidationError) -> bool:
    """True if no member of the item's union has the tag of this event. An event that reports an error never counts."""
    details = error.errors(include_url=False)[0]
    return (
        details["type"] == "union_tag_invalid"
        and details["loc"] == ()
        and "error" not in (event.event, details["ctx"]["tag"])
    )


def line_converter(item_type: typing.Any) -> typing.Callable[[str], typing.Any]:
    """How to convert a line to item_type. Only unions need more than hydrate_content."""
    members = type_utils.union_members(item_type)
    if len(members) == 1:
        return lambda line: hydrate_content(line, members[0])

    adapter = pydantic.TypeAdapter(item_type)

    def convert(line: str) -> typing.Any:
        try:
            return adapter.validate_json(line)
        except pydantic.ValidationError as error:
            if str in members and error.errors(include_url=False)[0]["type"] == "json_invalid":
                return line
            raise

    return convert


def hydrate_content(content: str, inner_type: typing.Any) -> typing.Any:
    """
    Convert string content to the appropriate type.

    Logic:
    - If inner_type is str: return as-is
    - If inner_type is dict: parse JSON to dict
    - If inner_type is Pydantic model: parse JSON and validate
    - Otherwise: attempt JSON parsing, fallback to string
    """
    # Case 1: Just return string
    if inner_type is str:
        return content

    # Case 2: Return as dict
    if inner_type is dict:
        return json.loads(content)

    # Case 3: Pydantic model - parse and validate
    if type_utils.is_pydantic_model(inner_type):
        data = json.loads(content)
        return inner_type.model_validate(data)

    # Case 4: TypedDict
    if type_utils.is_typeddict(inner_type):
        data = json.loads(content)
        if not isinstance(data, dict):
            raise TypeError(f"Expected dict for TypedDict {inner_type.__name__}, got {type(data).__name__}")
        return data

    # Default: Try JSON, fallback to string
    try:
        return json.loads(content)
    except (json.JSONDecodeError, ValueError):
        return content
