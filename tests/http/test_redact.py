import logging

import pytest

from clientele.api import APIClient, BaseConfig
from clientele.http import HTTPStatusError, Response, redact
from clientele.testing import ResponseFactory, configure_client_for_testing


@pytest.mark.parametrize(
    "name", ["Authorization", "authorisation", "X-Auth-Token", "Set-Cookie", "X-API-Key", "apikey"]
)
def test_secret_names(name: str) -> None:
    assert redact.is_secret(name)


@pytest.mark.parametrize("name", ["author", "authors", "Content-Type", "keyword", "monkey", "design"])
def test_other_names(name: str) -> None:
    assert not redact.is_secret(name)


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://a.com/x?page=2&q=a%20b", "https://a.com/x?page=2&q=a%20b"),
        ("https://a.com/x?api_key=s3cret&page=2", "https://a.com/x?api_key=[redacted]&page=2"),
        ("https://user:s3cret@a.com:8000/x", "https://user:[redacted]@a.com:8000/x"),
        ("/x", "/x"),
        ("", ""),
        ("https://[s3cret/x", "[redacted]"),
    ],
)
def test_redact_url(url: str, expected: str) -> None:
    assert redact.redact_url(url) == expected


def test_exception_message_has_no_secret() -> None:
    response = Response(status_code=500, headers={}, content=b"", request_url="https://a.com/x?token=s3cret")
    with pytest.raises(HTTPStatusError) as error:
        response.raise_for_status()

    assert "s3cret" not in str(error.value)
    assert error.value.response.request_url.endswith("s3cret")


@pytest.mark.parametrize("content_type", [None, "application/x-www-form-urlencoded"])
def test_log_has_no_secret(caplog: pytest.LogCaptureFixture, content_type: str | None) -> None:
    config = BaseConfig(
        base_url="https://a.com",
        headers={"Authorization": "Bearer s3cret", "X-Team": "blue"},
        logger=logging.getLogger("test_redact"),
    )
    client = APIClient(config=config)
    backend = configure_client_for_testing(client)
    backend.queue_response("/login", ResponseFactory.ok({}, headers={"Set-Cookie": "id=s3cret"}))

    with caplog.at_level(logging.DEBUG, logger="test_redact"):
        client.request(
            "POST",
            "/login",
            response_map={200: None},
            data={"user": {"name": "ann", "password": "s3cret"}} if content_type is None else {"password": "s3cret"},
            query={"api_key": "s3cret", "page": 2},
            content_type=content_type,
        )

    assert "s3cret" not in caplog.text
    assert "blue" in caplog.text and "'page': 2" in caplog.text
    sent = backend.requests[0]["kwargs"]
    assert sent["headers"]["Authorization"] == "Bearer s3cret" and sent["params"]["api_key"] == "s3cret"
