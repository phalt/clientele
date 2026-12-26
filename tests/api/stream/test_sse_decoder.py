"""Tests for clientele.api.stream._sse_decoder."""

import typing

import httpx2
import pytest

from clientele.api.stream import _sse_decoder, sse
from tests.api.stream import sse_bodies

EVENT_BODIES = pytest.mark.parametrize(("body", "expected"), sse_bodies.BODIES.values(), ids=sse_bodies.BODIES)


def decode(chunks: typing.Iterable[bytes], **options: typing.Any) -> list[sse.ServerSentEvent]:
    decoder = _sse_decoder.SSEDecoder(**options)
    return [event for chunk in chunks for event in decoder.decode(chunk)]


class TestEvents:
    @EVENT_BODIES
    def test_whole_body(self, body, expected):
        assert decode([body]) == expected

    @EVENT_BODIES
    def test_body_split_at_every_offset(self, body, expected):
        for offset in range(len(body) + 1):
            assert decode([body[:offset], b"", body[offset:]]) == expected, offset

    @EVENT_BODIES
    def test_body_one_byte_at_a_time(self, body, expected):
        assert decode([bytes([byte]) for byte in body]) == expected

    @pytest.mark.parametrize("line_end", [b"\n", b"\r", b"\r\n"])
    def test_event_does_not_wait_for_the_next_chunk(self, line_end):
        assert decode([b"data: a" + line_end * 2]) == [sse.ServerSentEvent(data="a")]

    def test_retry_with_too_many_digits_is_ignored(self):
        assert decode([b"retry: " + b"9" * 5000 + b"\ndata: a\n\n"]) == [sse.ServerSentEvent(data="a")]

    def test_json(self):
        assert sse.ServerSentEvent(data='{"a": 1}').json() == {"a": 1}


class TestState:
    def test_last_event_id_is_set_by_a_block_without_data(self):
        decoder = _sse_decoder.SSEDecoder()
        assert decoder.last_event_id == ""
        assert list(decoder.decode(b"id: 7\n")) == []
        assert decoder.last_event_id == "", "the block isn't complete"
        assert list(decoder.decode(b"\n")) == []
        assert decoder.last_event_id == "7"

    @pytest.mark.parametrize(
        ("body", "in_event"),
        [
            (b"", False),
            (b"data: a\n\n", False),
            (b"data: a\n\n: bye", False),
            (b"data: a\n\n: bye\n", False),
            (b"data: a\n", True),
            (b"data: a", True),
            (b"data: a\n: note", True),
            (b"event: a\r\n", True),
            (b"\xef\xbb\xbf", False),
        ],
    )
    def test_in_event(self, body, in_event):
        decoder = _sse_decoder.SSEDecoder()
        for byte in body:
            list(decoder.decode(bytes([byte])))
        assert decoder.in_event is in_event


class TestMaxEventSize:
    def test_event_at_the_limit(self):
        body = b"event: a\ndata: 1234\n\n"
        assert len(decode([body * 3], max_event_size=18)) == 3
        with pytest.raises(_sse_decoder.EventSizeError, match=r"max_event_size \(17 bytes\)"):
            decode([body], max_event_size=17)

    @pytest.mark.parametrize("prefix", [b"data: ", b": "])
    def test_line_that_never_ends(self, prefix):
        decoder = _sse_decoder.SSEDecoder(max_event_size=100)
        with pytest.raises(_sse_decoder.EventSizeError):
            for chunk in [prefix, *[b"x" * 10] * 20]:
                list(decoder.decode(chunk))

    def test_event_that_never_ends(self):
        with pytest.raises(_sse_decoder.EventSizeError):
            decode([b"data: x\n"] * 100, max_event_size=100)

    def test_events_before_the_large_one_are_yielded(self):
        events = _sse_decoder.SSEDecoder(max_event_size=10).decode(b"data: a\n\ndata: 1234567890\n\n")
        assert next(events) == sse.ServerSentEvent(data="a")
        with pytest.raises(_sse_decoder.EventSizeError):
            next(events)

    def test_comments_do_not_count(self):
        assert decode([b": 1234567890\n" * 5 + b"data: a\n\n"], max_event_size=10) == [sse.ServerSentEvent(data="a")]

    def test_no_limit_by_default(self):
        assert len(decode([b"data: " + b"x" * 2_000_000, b"\n\n"])[0].data) == 2_000_000


class TestAgainstHttpx2:
    """httpx2's own decoder is the reference, apart from the listed differences."""

    @staticmethod
    def httpx2_events(body: bytes) -> list[sse.ServerSentEvent]:
        def respond(_: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(200, content=body, headers={"content-type": "text/event-stream"})

        with httpx2.Client(transport=httpx2.MockTransport(respond)) as client:
            with client.sse("https://api.example.com/events") as source:
                return [sse.ServerSentEvent(e.event, e.data, e.id, e.retry) for e in source]

    @pytest.mark.parametrize(("body", "expected"), sse_bodies.SAME_AS_HTTPX2.values(), ids=sse_bodies.SAME_AS_HTTPX2)
    def test_same_events(self, body, expected):
        assert self.httpx2_events(body) == decode([body]) == expected

    @pytest.mark.parametrize(
        ("body", "standard", "theirs"),
        sse_bodies.DIFFERENT_FROM_HTTPX2.values(),
        ids=sse_bodies.DIFFERENT_FROM_HTTPX2,
    )
    def test_listed_differences(self, body, standard, theirs):
        """If httpx2 fixes one of these, this fails: move the body to SAME_AS_HTTPX2."""
        assert decode([body]) == standard
        assert self.httpx2_events(body) == theirs
