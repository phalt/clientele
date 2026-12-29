from __future__ import annotations

import inspect
import typing

import pydantic

from clientele.schemas import DecimalNumber, ListResponse  # noqa


class Book(pydantic.BaseModel):
    id: int
    title: str
    author: str
    year: int | None = None
    genre: str | None = None
    in_stock: bool


class Error(pydantic.BaseModel):
    error: str
    code: int


class GraphQLRequest(pydantic.BaseModel):
    query: str
    variables: dict[str, typing.Any] | None = None
    operation_name: str | None = pydantic.Field(default=None, alias="operationName")

    model_config = pydantic.ConfigDict(populate_by_name=True, serialize_by_alias=True)


class HTTPValidationError(pydantic.BaseModel):
    detail: typing.Optional[list["ValidationError"]] = None


class NameTaken(pydantic.BaseModel):
    error: str
    suggestion: str


class NewBook(pydantic.BaseModel):
    title: str
    author: str = "Unknown"


class NewOrder(pydantic.BaseModel):
    book_id: int
    quantity: int


class NewUser(pydantic.BaseModel):
    name: str
    email: str | None = None


class Order(pydantic.BaseModel):
    id: int
    status: str


class User(pydantic.BaseModel):
    id: int
    name: str
    email: str


class UserChanges(pydantic.BaseModel):
    name: str | None = None
    email: str | None = None


class ValidationError(pydantic.BaseModel):
    loc: list[str | int]
    msg: str
    type_: str = pydantic.Field(alias="type")
    input: typing.Optional[typing.Any] = None
    ctx: typing.Optional[dict[str, typing.Any]] = None

    model_config = pydantic.ConfigDict(populate_by_name=True, serialize_by_alias=True)


class ResponseListOrders(ListResponse[Order]):
    pass


class ResponseMe(pydantic.RootModel[typing.Any]):
    pass


class MeHeaders(pydantic.BaseModel):
    authorization: str = pydantic.Field(serialization_alias="authorization")


class ResponseSearchBooks(ListResponse[Book]):
    pass


class ResponseListGenres(ListResponse[str]):
    pass


class ResponseListAuthors(ListResponse[str]):
    pass


class ResponseGetItem(pydantic.RootModel[typing.Any]):
    pass


class ResponseSearch(ListResponse[Book]):
    pass


class Events200Response(pydantic.RootModel[typing.Any]):
    pass


class ResponseCreateEvent(pydantic.RootModel[typing.Any]):
    pass


class Event(pydantic.RootModel[dict[str, typing.Any]]):
    pass


class Status200Response(pydantic.RootModel[typing.Any]):
    pass


class StatusPost200Response(pydantic.RootModel[typing.Any]):
    pass


class StatusPut200Response(pydantic.RootModel[typing.Any]):
    pass


class StatusPatch200Response(pydantic.RootModel[typing.Any]):
    pass


class StatusDelete200Response(pydantic.RootModel[typing.Any]):
    pass


class Flaky200Response(pydantic.RootModel[typing.Any]):
    pass


class Stream200Response(pydantic.RootModel[typing.Any]):
    pass


class Tokens200Response(pydantic.RootModel[typing.Any]):
    pass


class Export200Response(pydantic.RootModel[typing.Any]):
    pass


class Logs200Response(pydantic.RootModel[typing.Any]):
    pass


class Summary200Response(pydantic.RootModel[typing.Any]):
    pass


class Chat200Response(pydantic.RootModel[typing.Any]):
    pass


class Body(pydantic.RootModel[dict[str, typing.Any]]):
    pass


class BuildEvents200Response(pydantic.RootModel[typing.Any]):
    pass


class Prices200Response(pydantic.RootModel[typing.Any]):
    pass


class PricesHeaders(pydantic.BaseModel):
    last_event_id: int = pydantic.Field(serialization_alias="last-event-id")


class Mcp200Response(pydantic.RootModel[typing.Any]):
    pass


class Message(pydantic.RootModel[dict[str, typing.Any]]):
    pass


class ResponseExecute(pydantic.RootModel[typing.Any]):
    pass


def get_subclasses_from_same_file() -> list[typing.Type[pydantic.BaseModel]]:
    """
    Due to how Python declares classes in a module,
    we need to update_forward_refs for all the schemas generated
    here in the situation where there are nested classes.
    """
    calling_frame = inspect.currentframe()
    if not calling_frame:
        return []
    else:
        calling_frame = calling_frame.f_back
    module = inspect.getmodule(calling_frame)

    subclasses = []
    for _, c in inspect.getmembers(module):
        if inspect.isclass(c) and issubclass(c, pydantic.BaseModel) and c != pydantic.BaseModel:
            subclasses.append(c)

    return subclasses


subclasses: list[typing.Type[pydantic.BaseModel]] = get_subclasses_from_same_file()
for c in subclasses:
    c.model_rebuild()
