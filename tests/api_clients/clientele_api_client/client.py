from __future__ import annotations

import typing

from clientele import api as clientele_api
from tests.api_clients.clientele_api_client import config, schemas

client = clientele_api.APIClient(config=config.Config())


@client.get("/users/{user_id}", response_map={200: schemas.User, 404: schemas.Error, 422: schemas.HTTPValidationError})
def get_user(
    result: schemas.Error | schemas.HTTPValidationError | schemas.User, user_id: int
) -> schemas.Error | schemas.HTTPValidationError | schemas.User:
    """Get User

    Ids 1 to 500 exist. A negative id gives a 500, to show an error that the client did not expect.
    """
    return result


@client.put("/users/{user_id}", response_map={200: schemas.User, 404: schemas.Error, 422: schemas.HTTPValidationError})
def replace_user(
    result: schemas.Error | schemas.HTTPValidationError | schemas.User, data: schemas.UserChanges, user_id: int
) -> schemas.Error | schemas.HTTPValidationError | schemas.User:
    """Replace User"""
    return result


@client.patch(
    "/users/{user_id}", response_map={200: schemas.User, 404: schemas.Error, 422: schemas.HTTPValidationError}
)
def change_user(
    result: schemas.Error | schemas.HTTPValidationError | schemas.User, data: schemas.UserChanges, user_id: int
) -> schemas.Error | schemas.HTTPValidationError | schemas.User:
    """Change User"""
    return result


@client.delete("/users/{user_id}", response_map={204: None, 404: schemas.Error, 422: schemas.HTTPValidationError})
def delete_user(
    result: schemas.Error | schemas.HTTPValidationError | None, user_id: int
) -> schemas.Error | schemas.HTTPValidationError | None:
    """Delete User"""
    return result


@client.post("/users", response_map={201: schemas.User, 409: schemas.NameTaken, 422: schemas.HTTPValidationError})
def create_user(
    result: schemas.HTTPValidationError | schemas.NameTaken | schemas.User, data: schemas.NewUser
) -> schemas.HTTPValidationError | schemas.NameTaken | schemas.User:
    """Create User

    The name `Grace` is taken, and gives a 409.
    """
    return result


@client.get("/users/{user_id}/orders", response_map={200: schemas.ResponseListOrders, 422: schemas.HTTPValidationError})
def list_orders(
    result: schemas.HTTPValidationError | schemas.ResponseListOrders, user_id: int
) -> schemas.HTTPValidationError | schemas.ResponseListOrders:
    """List Orders"""
    return result


@client.get("/me", response_map={200: schemas.ResponseMe, 422: schemas.HTTPValidationError})
def me(result: schemas.HTTPValidationError | schemas.ResponseMe) -> schemas.HTTPValidationError | schemas.ResponseMe:
    """Me

    Any bearer or basic credentials are accepted. They are not checked, stored or logged.
    """
    return result


@client.get("/books", response_map={200: schemas.ResponseSearchBooks, 422: schemas.HTTPValidationError})
def search_books(
    result: schemas.HTTPValidationError | schemas.ResponseSearchBooks,
    q: typing.Optional[str] = None,
    author: typing.Optional[str] = None,
    genre: typing.Optional[str] = None,
    order_by: typing.Annotated[typing.Optional[str], clientele_api.Query(alias="orderBy")] = None,
    limit: typing.Optional[int] = None,
    offset: typing.Optional[int] = None,
) -> schemas.HTTPValidationError | schemas.ResponseSearchBooks:
    """Search Books"""
    return result


@client.post("/books", response_map={201: schemas.Book, 422: schemas.HTTPValidationError})
def create_book(
    result: schemas.Book | schemas.HTTPValidationError, data: schemas.NewBook
) -> schemas.Book | schemas.HTTPValidationError:
    """Create Book

    A title from the catalogue gets the id of that book, so that a client can read it back.
    """
    return result


@client.get("/books/{book_id}", response_map={200: schemas.Book, 404: schemas.Error, 422: schemas.HTTPValidationError})
def get_book(
    result: schemas.Book | schemas.Error | schemas.HTTPValidationError, book_id: int
) -> schemas.Book | schemas.Error | schemas.HTTPValidationError:
    """Get Book

    Ids 1 to 45 exist.
    """
    return result


@client.get("/genres")
def list_genres(result: schemas.ResponseListGenres) -> schemas.ResponseListGenres:
    """List Genres"""
    return result


@client.get("/authors", response_map={200: schemas.ResponseListAuthors, 422: schemas.HTTPValidationError})
def list_authors(
    result: schemas.HTTPValidationError | schemas.ResponseListAuthors,
    limit: typing.Optional[int] = None,
    offset: typing.Optional[int] = None,
) -> schemas.HTTPValidationError | schemas.ResponseListAuthors:
    """List Authors"""
    return result


@client.post("/orders", response_map={201: schemas.Order, 404: schemas.Error, 422: schemas.HTTPValidationError})
def create_order(
    result: schemas.Error | schemas.HTTPValidationError | schemas.Order, data: schemas.NewOrder
) -> schemas.Error | schemas.HTTPValidationError | schemas.Order:
    """Create Order"""
    return result


@client.get("/items/{item_id}", response_map={200: schemas.ResponseGetItem, 422: schemas.HTTPValidationError})
def get_item(
    result: schemas.HTTPValidationError | schemas.ResponseGetItem, item_id: int
) -> schemas.HTTPValidationError | schemas.ResponseGetItem:
    """Get Item"""
    return result


@client.get("/search", response_map={200: schemas.ResponseSearch, 422: schemas.HTTPValidationError})
def search(
    result: schemas.HTTPValidationError | schemas.ResponseSearch,
    query_: typing.Annotated[typing.Optional[str], clientele_api.Query(alias="query")] = None,
    limit: typing.Optional[int] = None,
) -> schemas.HTTPValidationError | schemas.ResponseSearch:
    """Search"""
    return result


@client.get("/events", response_map={200: schemas.Events200Response, 422: schemas.HTTPValidationError})
def events(
    result: schemas.Events200Response | schemas.HTTPValidationError, delay: typing.Optional[float] = None
) -> schemas.Events200Response | schemas.HTTPValidationError:
    """Events"""
    return result


@client.post("/events", response_map={201: schemas.ResponseCreateEvent, 422: schemas.HTTPValidationError})
def create_event(
    result: schemas.HTTPValidationError | schemas.ResponseCreateEvent, data: schemas.Event
) -> schemas.HTTPValidationError | schemas.ResponseCreateEvent:
    """Create Event"""
    return result


@client.get("/status/{status_code}", response_map={200: schemas.Status200Response, 422: schemas.HTTPValidationError})
def status(
    result: schemas.HTTPValidationError | schemas.Status200Response, status_code: int
) -> schemas.HTTPValidationError | schemas.Status200Response:
    """Status"""
    return result


@client.post(
    "/status/{status_code}", response_map={200: schemas.StatusPost200Response, 422: schemas.HTTPValidationError}
)
def status_post(
    result: schemas.HTTPValidationError | schemas.StatusPost200Response, status_code: int
) -> schemas.HTTPValidationError | schemas.StatusPost200Response:
    """Status"""
    return result


@client.put("/status/{status_code}", response_map={200: schemas.StatusPut200Response, 422: schemas.HTTPValidationError})
def status_put(
    result: schemas.HTTPValidationError | schemas.StatusPut200Response, status_code: int
) -> schemas.HTTPValidationError | schemas.StatusPut200Response:
    """Status"""
    return result


@client.patch(
    "/status/{status_code}", response_map={200: schemas.StatusPatch200Response, 422: schemas.HTTPValidationError}
)
def status_patch(
    result: schemas.HTTPValidationError | schemas.StatusPatch200Response, status_code: int
) -> schemas.HTTPValidationError | schemas.StatusPatch200Response:
    """Status"""
    return result


@client.delete(
    "/status/{status_code}", response_map={200: schemas.StatusDelete200Response, 422: schemas.HTTPValidationError}
)
def status_delete(
    result: schemas.HTTPValidationError | schemas.StatusDelete200Response, status_code: int
) -> schemas.HTTPValidationError | schemas.StatusDelete200Response:
    """Status"""
    return result


@client.get("/flaky", response_map={200: schemas.Flaky200Response, 422: schemas.HTTPValidationError})
def flaky(
    result: schemas.Flaky200Response | schemas.HTTPValidationError, ready_at: float
) -> schemas.Flaky200Response | schemas.HTTPValidationError:
    """Flaky

    503 until the Unix time `ready_at`, then 200. The client brings the state, so the server has none.
    """
    return result


@client.get("/stream/{n}", response_map={200: schemas.Stream200Response, 422: schemas.HTTPValidationError})
def stream(
    result: schemas.HTTPValidationError | schemas.Stream200Response, n: int, delay: typing.Optional[float] = None
) -> schemas.HTTPValidationError | schemas.Stream200Response:
    """Stream"""
    return result


@client.get("/stream", response_map={200: schemas.Tokens200Response, 422: schemas.HTTPValidationError})
def tokens(
    result: schemas.HTTPValidationError | schemas.Tokens200Response, delay: typing.Optional[float] = None
) -> schemas.HTTPValidationError | schemas.Tokens200Response:
    """Tokens"""
    return result


@client.get("/export", response_map={200: schemas.Export200Response, 422: schemas.HTTPValidationError})
def export(
    result: schemas.Export200Response | schemas.HTTPValidationError, delay: typing.Optional[float] = None
) -> schemas.Export200Response | schemas.HTTPValidationError:
    """Export"""
    return result


@client.get("/logs", response_map={200: schemas.Logs200Response, 422: schemas.HTTPValidationError})
def logs(
    result: schemas.HTTPValidationError | schemas.Logs200Response, delay: typing.Optional[float] = None
) -> schemas.HTTPValidationError | schemas.Logs200Response:
    """Logs"""
    return result


@client.get(
    "/books/{book_id}/summary", response_map={200: schemas.Summary200Response, 422: schemas.HTTPValidationError}
)
def summary(
    result: schemas.HTTPValidationError | schemas.Summary200Response, book_id: int, delay: typing.Optional[float] = None
) -> schemas.HTTPValidationError | schemas.Summary200Response:
    """Summary"""
    return result


@client.post("/chat", response_map={200: schemas.Chat200Response, 422: schemas.HTTPValidationError})
def chat(
    result: schemas.Chat200Response | schemas.HTTPValidationError,
    data: schemas.Body,
    delay: typing.Optional[float] = None,
) -> schemas.Chat200Response | schemas.HTTPValidationError:
    """Chat

    Sends the prompt back, one word at a time, in the format of an LLM API. No LLM is used.
    """
    return result


@client.get(
    "/builds/{build_id}/events", response_map={200: schemas.BuildEvents200Response, 422: schemas.HTTPValidationError}
)
def build_events(
    result: schemas.BuildEvents200Response | schemas.HTTPValidationError,
    build_id: int,
    delay: typing.Optional[float] = None,
) -> schemas.BuildEvents200Response | schemas.HTTPValidationError:
    """Build Events"""
    return result


@client.get("/prices", response_map={200: schemas.Prices200Response, 422: schemas.HTTPValidationError})
def prices(
    result: schemas.HTTPValidationError | schemas.Prices200Response, delay: typing.Optional[float] = None
) -> schemas.HTTPValidationError | schemas.Prices200Response:
    """Prices

    Closes after 3 events. The client continues with `Last-Event-ID`, and gets a 204 after the last price.
    """
    return result


@client.post("/mcp", response_map={200: schemas.Mcp200Response, 422: schemas.HTTPValidationError})
def mcp(
    result: schemas.HTTPValidationError | schemas.Mcp200Response,
    data: schemas.Message,
    stream: typing.Optional[bool] = None,
) -> schemas.HTTPValidationError | schemas.Mcp200Response:
    """Mcp

    Answers `tools/list` as an MCP server does: with JSON, or with events if `?stream=true`.
    """
    return result


@client.post("/graphql", response_map={200: schemas.ResponseExecute, 422: schemas.HTTPValidationError})
def execute(
    result: schemas.HTTPValidationError | schemas.ResponseExecute, data: schemas.GraphQLRequest
) -> schemas.HTTPValidationError | schemas.ResponseExecute:
    """Execute"""
    return result
