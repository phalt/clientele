"""Request bodies that aren't JSON: forms, files and raw content."""

from __future__ import annotations

import dataclasses
import json
import typing
from urllib import parse

import httpx2
import pydantic
import pydantic_core

FORM = "application/x-www-form-urlencoded"
MULTIPART = "multipart/form-data"


@dataclasses.dataclass(frozen=True)
class EncodedBody:
    """A body as it is sent, with the `Content-Type` header that describes it."""

    content: bytes
    content_type: str


def is_json(content_type: str | None) -> bool:
    """JSON is the default, so no content type means JSON too."""
    return content_type is None or "json" in content_type.lower()


def encode(data: typing.Any, content_type: str, *, exclude_unset: bool = False) -> EncodedBody:
    """
    Encode a request body for a content type that isn't JSON.

    Forms take a model or a dict. Any other content type takes `str` or `bytes`, and is sent as it is.
    """
    media_type = content_type.partition(";")[0].strip().lower()
    if isinstance(data, pydantic.RootModel):
        data = data.root
    if media_type in (FORM, MULTIPART):
        fields = _form_fields(data, exclude_unset)
        return _encode_multipart(fields) if media_type == MULTIPART else _encode_form(fields, content_type)
    if isinstance(data, str):
        data = data.encode()
    if not isinstance(data, bytes):
        raise TypeError(
            f"A body with the content type '{content_type}' must be str or bytes, not {type(data).__name__}"
        )
    return EncodedBody(data, content_type)


def _form_fields(data: typing.Any, exclude_unset: bool) -> list[tuple[str, str | bytes]]:
    """
    Flatten a model or a dict to form fields. A list becomes a repeated field. None is left out,
    because a form has no way to say null.
    """
    if isinstance(data, pydantic.BaseModel):
        data = data.model_dump(exclude_unset=exclude_unset)
    if not isinstance(data, dict):
        raise TypeError(f"A form body must be a model or a dict, not {type(data).__name__}")
    fields = []
    for name, value in data.items():
        for item in value if isinstance(value, (list, tuple)) else [value]:
            if item is not None:
                fields.append((name, _form_value(item)))
    return fields


def _form_value(value: typing.Any) -> str | bytes:
    if isinstance(value, bytes):
        return value
    value = pydantic_core.to_jsonable_python(value)
    return value if isinstance(value, str) else json.dumps(value)


def _encode_form(fields: list[tuple[str, str | bytes]], content_type: str) -> EncodedBody:
    return EncodedBody(parse.urlencode(fields).encode(), content_type)


def _encode_multipart(fields: list[tuple[str, str | bytes]]) -> EncodedBody:
    """Send `bytes` as a file, named after its field, and everything else as a plain field."""
    parts: list[typing.Any] = [
        (name, (name, value, "application/octet-stream") if isinstance(value, bytes) else (None, value))
        for name, value in fields
    ]
    request = httpx2.Request("POST", "http://multipart", files=parts)
    return EncodedBody(request.read(), request.headers.get("content-type", MULTIPART))
