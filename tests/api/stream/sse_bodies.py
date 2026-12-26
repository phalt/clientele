"""SSE bodies, and the events that the WHATWG standard gives for them."""

from clientele.api.stream.sse import ServerSentEvent as Event

# httpx2 gives the same events for these.
SAME_AS_HTTPX2: dict[str, tuple[bytes, list[Event]]] = {
    "empty body": (b"", []),
    "one event": (b"data: hello\n\n", [Event(data="hello")]),
    "all fields": (
        b"event: token\ndata: hi\nid: 7\nretry: 3000\n\n",
        [Event(event="token", data="hi", id="7", retry=3000)],
    ),
    "CRLF": (b"event: a\r\ndata: 1\r\n\r\ndata: 2\r\n\r\n", [Event(event="a", data="1"), Event(data="2")]),
    "CR": (b"data: 1\r\rdata: 2\r\r", [Event(data="1"), Event(data="2")]),
    "mixed line endings": (b"data: 1\r\ndata: 2\rdata: 3\n\r\n", [Event(data="1\n2\n3")]),
    "several data lines": (b"data: YHOO\ndata: +2\ndata: 10\n\n", [Event(data="YHOO\n+2\n10")]),
    "empty data": (b"data\n\ndata\ndata\n\ndata:\n\n", [Event(data=""), Event(data="\n"), Event(data="")]),
    "one space after the colon is removed": (
        b"data:test\n\ndata: test\n\ndata:  test\n\n",
        [Event(data="test"), Event(data="test"), Event(data=" test")],
    ),
    "colons in the value": (b'data: {"a": "b:c"}\n\n', [Event(data='{"a": "b:c"}')]),
    "comments": (b": keep-alive\n\ndata: a\n: note\ndata: b\n\n:\n\n", [Event(data="a\nb")]),
    "unknown field": (b"foo: 1\ndata: a\nDATA: b\n\n", [Event(data="a")]),
    "extra blank lines": (b"\n\ndata: a\n\n\n\ndata: b\n\n", [Event(data="a"), Event(data="b")]),
    "event name is for one event": (b"event: a\ndata: 1\n\ndata: 2\n\n", [Event(event="a", data="1"), Event(data="2")]),
    "empty event name": (b"event:\ndata: 1\n\n", [Event(data="1")]),
    "id lasts until it changes": (
        b"id: 1\ndata: a\n\ndata: b\n\nid\ndata: c\n\n",
        [Event(data="a", id="1"), Event(data="b", id="1"), Event(data="c")],
    ),
    "id with NUL is ignored": (
        b"id: 1\ndata: a\n\nid: 2\0\ndata: b\n\n",
        [Event(data="a", id="1"), Event(data="b", id="1")],
    ),
    "retry that is not a number": (b"retry: soon\ndata: a\n\nretry:\ndata: b\n\n", [Event(data="a"), Event(data="b")]),
    "incomplete last event": (b"data: a\n\ndata: b\n", [Event(data="a")]),
    "incomplete last line": (b"data: a\n\ndata: b", [Event(data="a")]),
    "multi-byte characters": (
        "event: café\ndata: 日本 \U0001f600\n\n".encode(),
        [Event(event="café", data="日本 \U0001f600")],
    ),
    "line separators that SSE does not have": (
        "data: a\u2028b\u2029c\x85d\x0be\x0cf\n\n".encode(),
        [Event(data="a\u2028b\u2029c\x85d\x0be\x0cf")],
    ),
    "invalid UTF-8": (b"data: a\xffb\xe6\x97\n\n", [Event(data="a\ufffdb\ufffd")]),
}

# httpx2 gives other events for these: (body, events by the standard, events by httpx2).
DIFFERENT_FROM_HTTPX2: dict[str, tuple[bytes, list[Event], list[Event]]] = {
    "retry without data": (b"retry: 3000\n\ndata: a\n\n", [Event(data="a")], [Event(retry=3000), Event(data="a")]),
    "id without data": (b"id: 7\n\ndata: a\n\n", [Event(data="a", id="7")], [Event(id="7"), Event(data="a", id="7")]),
    "event name without data": (
        b"event: done\n\ndata: a\n\n",
        [Event(data="a")],
        [Event(event="done"), Event(data="a")],
    ),
    "negative retry": (b"retry: -5\ndata: a\n\n", [Event(data="a")], [Event(data="a", retry=-5)]),
    "retry with underscores": (b"retry: 1_000\ndata: a\n\n", [Event(data="a")], [Event(data="a", retry=1000)]),
    "retry with other digits": ("retry: ٣\ndata: a\n\n".encode(), [Event(data="a")], [Event(data="a", retry=3)]),
    "byte order mark": (b"\xef\xbb\xbfdata: a\n\ndata: b\n\n", [Event(data="a"), Event(data="b")], [Event(data="b")]),
}

BODIES: dict[str, tuple[bytes, list[Event]]] = {
    **SAME_AS_HTTPX2,
    **{name: (body, events) for name, (body, events, _) in DIFFERENT_FROM_HTTPX2.items()},
    # A second mark is text, so the field name isn't "data"
    "two byte order marks": (b"\xef\xbb\xbf\xef\xbb\xbfdata: a\n\ndata: b\n\n", [Event(data="b")]),
}
