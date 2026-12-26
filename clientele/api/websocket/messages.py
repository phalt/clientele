"""Convert between the messages of a WebSocket and the types in the function's annotation."""

from __future__ import annotations

import typing

import pydantic
import pydantic_core
import typing_extensions

from clientele.api import type_utils

SKIP: typing.Any = object()
"""What Codec.decode returns for a message that ignore_unknown skips."""

_RAW_TYPES = (str, bytes)
_NEVER = (typing.Never, typing.NoReturn, typing_extensions.Never)


class InvalidMessage(Exception):
    """A received message doesn't match the type."""

    def __init__(self, reason: str, validation_error: pydantic.ValidationError | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.validation_error = validation_error


class Codec:
    """How to read and write the messages of one decorated function.

    Raises:
        TypeError: If the types can't be used with these settings.
    """

    def __init__(self, receive_type: typing.Any, send_type: typing.Any, *, ignore_unknown: bool = False) -> None:
        self._ignore_unknown = ignore_unknown
        self._raw_received = _raw_members(receive_type)
        self._raw_sent = _raw_members(send_type)
        self._adapter: pydantic.TypeAdapter[typing.Any] | None = None
        if self._raw_received is None:
            self._adapter = pydantic.TypeAdapter(receive_type)
        if ignore_unknown and (self._adapter is None or not type_utils.is_discriminated_union(self._adapter)):
            raise TypeError(
                "ignore_unknown=True needs a discriminated union, such as "
                f"Annotated[A | B, Field(discriminator='type')], but the received type is {receive_type}."
            )

    def decode(self, message: str | bytes) -> typing.Any:
        """Convert a received message. Returns SKIP if it must be skipped.

        Raises:
            InvalidMessage: If the message does not match the type.
        """
        if self._raw_received is not None:
            if not isinstance(message, self._raw_received):
                kind = "text" if isinstance(message, str) else "binary"
                raise InvalidMessage(f"A {kind} message does not match the received type of the WebSocket")
            return message
        assert self._adapter is not None
        try:
            return self._adapter.validate_json(message)
        except pydantic.ValidationError as error:
            if self._ignore_unknown and _is_unknown(error):
                return SKIP
            raise InvalidMessage("A message does not match the received type of the WebSocket", error)

    def encode(self, message: typing.Any, to_jsonable: typing.Callable[[typing.Any], typing.Any]) -> str | bytes:
        """Convert a message to send.

        Raises:
            TypeError: If the message can't have the sent type.
        """
        if self._raw_sent is None:
            return pydantic_core.to_json(to_jsonable(message)).decode()
        if not isinstance(message, self._raw_sent):
            expected = " or ".join(t.__name__ for t in self._raw_sent) or "no messages"
            raise TypeError(f"This WebSocket sends {expected}, not {type(message).__name__}")
        return message


def _raw_members(annotation: typing.Any) -> tuple[type, ...] | None:
    """The types of messages that are not JSON, or None if the messages are JSON. Empty for Never."""
    members = type_utils.union_members(annotation)
    if members[0] in _NEVER:
        return ()
    raw = tuple(member for member in members if member in _RAW_TYPES)
    if not raw:
        return None
    if len(raw) < len(members):
        raise TypeError(
            f"{annotation} mixes str or bytes with other types. Use only str and bytes, or only JSON types."
        )
    return raw


def _is_unknown(error: pydantic.ValidationError) -> bool:
    """True if no member of the union has the tag of this message. A message that reports an error never counts."""
    details = error.errors(include_url=False)[0]
    return details["type"] == "union_tag_invalid" and details["loc"] == () and details["ctx"]["tag"] != "error"
