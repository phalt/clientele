"""Keep secrets out of logs and exception messages."""

from __future__ import annotations

import re
import typing
from urllib import parse

REDACTED = "[redacted]"

# Names of headers, query parameters and fields that hold secrets. "author" isn't one, but "authorization" is.
_SECRET_NAME = re.compile(
    r"auth(?!or(?!i[sz]))|token|secret|passw|cookie|session|credential|signature|(api|access|private)[-_]?key|^(key|sig)$",
    re.IGNORECASE,
)


def is_secret(name: str) -> bool:
    return _SECRET_NAME.search(name) is not None


def redact(value: typing.Any) -> typing.Any:
    """Copy headers, query parameters or a JSON body, without the values that have a secret's name."""
    if isinstance(value, typing.Mapping):
        return {k: REDACTED if v is not None and is_secret(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


def redact_url(url: str) -> str:
    """Remove the password, and the query values that have a secret's name, from a URL."""
    try:
        parts = parse.urlsplit(url)
    except ValueError:
        return REDACTED
    user, at, host = parts.netloc.rpartition("@")
    name, colon, _ = user.partition(":")
    netloc = f"{name}{colon and ':' + REDACTED}{at}{host}"
    fields = [field.partition("=") for field in parts.query.split("&")]
    query = "&".join(
        f"{name}={REDACTED}" if equals and is_secret(parse.unquote_plus(name)) else f"{name}{equals}{value}"
        for name, equals, value in fields
    )
    return parts._replace(netloc=netloc, query=query).geturl()
