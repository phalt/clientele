"""The WebSocket engine against bytes that the tests make, so that they control every boundary."""

from __future__ import annotations

import collections
import typing

import anyio
import pytest
import wsproto
from wsproto import connection as ws_connection
from wsproto import events

from clientele.http import websocket_engine
from clientele.http.backends import CloseFrame


class Peer:
    """The server's side of a connection, and the transport of the client's side."""

    def __init__(self, *incoming: events.Event | bytes) -> None:
        self.protocol = ws_connection.Connection(wsproto.ConnectionType.SERVER)
        self.reads = collections.deque(
            part if isinstance(part, bytes) else self.protocol.send(part) for part in incoming
        )
        self.written = b""
        self.closed = False
        self.waits: list[float | None] = []

    def split(self, size: int) -> typing.Self:
        data = b"".join(self.reads)
        self.reads = collections.deque(data[i : i + size] for i in range(0, len(data), size))
        return self

    def received(self) -> list[events.Event]:
        """What the client sent."""
        self.protocol.receive_data(self.written)
        self.written = b""
        return list(self.protocol.events())

    def read(self, timeout: float | None) -> bytes:
        self.waits.append(timeout)
        if self.reads:
            return self.reads.popleft()
        if timeout is None:
            return b""
        raise TimeoutError

    def write(self, data: bytes) -> None:
        self.written += data

    def close(self) -> None:
        self.closed = True


class AsyncPeer:
    def __init__(self, peer: Peer) -> None:
        self.peer = peer

    async def read(self, timeout: float | None) -> bytes:
        return self.peer.read(timeout)

    async def write(self, data: bytes) -> None:
        self.peer.write(data)

    async def close(self) -> None:
        self.peer.close()


def connect(peer: Peer, max_message_size: int | None = None) -> websocket_engine.Connection:
    return websocket_engine.Connection(peer, max_message_size=max_message_size, ping_interval=None)


def receive_all(peer: Peer, max_message_size: int | None = None) -> list[str | bytes | CloseFrame]:
    connection = connect(peer, max_message_size)
    items: list[str | bytes | CloseFrame] = []
    while not items or not isinstance(items[-1], CloseFrame):
        items.append(connection.receive())
    return items


def conversation() -> Peer:
    """Messages in parts, a character that is split between two parts, and pings between the parts."""
    return Peer(
        events.TextMessage("one"),
        events.Ping(b"a"),
        b"\x01\x04caf\xc3",
        b"\x89\x01b",
        b"\x00\x02\xa9!",
        b"\x80\x04\xe2\x82\xac?",
        events.BytesMessage(b"\x00\x01", message_finished=False),
        events.BytesMessage(b"\x02"),
        events.TextMessage(""),
        events.CloseConnection(4000, "bye"),
    )


EXPECTED = ["one", "café!€?", b"\x00\x01\x02", "", CloseFrame(4000, "bye")]


@pytest.mark.parametrize("size", [1, 2, 3, 5, 7, 1000])
def test_the_split_of_the_data_does_not_matter(size):
    peer = conversation().split(size)

    assert receive_all(peer) == EXPECTED

    assert [event.payload for event in peer.received() if isinstance(event, events.Pong)] == [b"a", b"b"]


@pytest.mark.parametrize("anyio_backend", ["asyncio", "trio"])
@pytest.mark.parametrize("size", [1, 1000])
def test_async_connection(size, anyio_backend):
    async def main():
        peer = conversation().split(size)
        connection = websocket_engine.AsyncConnection(AsyncPeer(peer), max_message_size=None, ping_interval=None)
        items = [await connection.receive() for _ in EXPECTED]
        await connection.close(1000, "")
        return peer, items

    peer, items = anyio.run(main, backend=anyio_backend)

    assert items == EXPECTED
    assert peer.closed


@pytest.mark.parametrize("parts", [1, 4])
def test_a_message_can_have_the_maximum_size_and_not_more(parts):
    def peer(text: str) -> Peer:
        step = -(-len(text) // parts)
        pieces = [text[i : i + step] for i in range(0, len(text), step)]
        return Peer(
            *(events.TextMessage(p, message_finished=p is pieces[-1]) for p in pieces), events.CloseConnection(1000)
        )

    # é is 2 bytes
    assert receive_all(peer("abcdefé"), max_message_size=8)[0] == "abcdefé"
    [end] = receive_all(peer("abcdefgé"), max_message_size=8)

    assert end == CloseFrame(1009, "A message is larger than 8 bytes")


def test_the_size_limit_is_for_each_message():
    peer = Peer(events.TextMessage("12345"), events.TextMessage("67890"), events.CloseConnection(1000))

    assert receive_all(peer, max_message_size=5)[:2] == ["12345", "67890"]


@pytest.mark.parametrize(
    ("data", "code"),
    [
        pytest.param(b"\x81\x02\xff\xff", 1007, id="not UTF-8"),
        pytest.param(b"\x83\x00", 1002, id="unknown opcode"),
        pytest.param(b"\x81\x80\x00\x00\x00\x00", 1002, id="masked"),
    ],
)
def test_a_broken_protocol_ends_the_connection(data, code):
    peer = Peer(data)
    connection = connect(peer)

    end = connection.receive()
    assert isinstance(end, CloseFrame)
    connection.close(end.code, "")

    assert end.code == code
    [close] = peer.received()
    assert isinstance(close, events.CloseConnection) and close.code == code


def test_a_close_message_without_a_code():
    assert receive_all(Peer(b"\x88\x00")) == [CloseFrame(1005)]


def test_the_end_of_the_data_is_an_error():
    connection = connect(Peer(b"\x81\x05he"))

    with pytest.raises(ConnectionResetError):
        connection.receive()


def test_close_waits_for_the_server_and_drops_its_messages():
    peer = Peer(events.TextMessage("too late"), events.CloseConnection(4001))
    connection = connect(peer)

    connection.close(4001, "done")

    [close] = peer.received()
    assert isinstance(close, events.CloseConnection) and (close.code, close.reason) == (4001, "done")
    assert not peer.reads
    assert peer.closed


def test_close_answers_the_server():
    peer = Peer(events.CloseConnection(4002, "bye"))
    connection = connect(peer)
    connection.receive()

    connection.close(1000, "")

    [close] = peer.received()
    assert isinstance(close, events.CloseConnection) and close.code == 4002


def test_a_failed_write_ends_the_connection(monkeypatch):
    """A part of the message can be on the network, so the next message would not be readable."""
    peer = Peer()
    connection = connect(peer)

    def fail(data: bytes) -> None:
        raise OSError("broken")

    monkeypatch.setattr(peer, "write", fail)
    with pytest.raises(OSError, match="broken"):
        connection.send("one")
    monkeypatch.undo()

    with pytest.raises(ConnectionError, match="not sent completely"):
        connection.send("two")
    assert peer.written == b""


def test_receive_timeout_keeps_what_arrived():
    data = b"\x81\x05hello"
    peer = Peer(data[:4])
    connection = connect(peer)
    with pytest.raises(TimeoutError):
        connection.receive(timeout=0.01)

    peer.reads.append(data[4:])

    assert connection.receive(timeout=0.01) == "hello"


HANDSHAKE_KEY = b"dGhlIHNhbXBsZSBub25jZQ=="  # The example in RFC 6455


@pytest.fixture
def handshake() -> websocket_engine.Handshake:
    handshake = websocket_engine.Handshake(["v1", "v2"])
    handshake._key = HANDSHAKE_KEY
    return handshake


def test_handshake(handshake):
    assert handshake.headers["Sec-WebSocket-Protocol"] == "v1, v2"
    answer = {"sec-websocket-accept": "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="}

    assert handshake.subprotocol(answer) is None
    assert handshake.subprotocol({**answer, "Sec-WebSocket-Protocol": "v2"}) == "v2"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"sec-websocket-accept": "wrong"},
        {"sec-websocket-accept": "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=", "sec-websocket-protocol": "v3"},
    ],
)
def test_an_answer_for_another_handshake_is_refused(handshake, headers):
    with pytest.raises(ConnectionError):
        handshake.subprotocol(headers)
