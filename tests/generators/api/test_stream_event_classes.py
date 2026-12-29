"""The items of a stream are `SSEEvent` classes if the document says which events there are."""

import subprocess
import sys
import typing

import pydantic
import pytest
from mypy import api as mypy_api

from clientele import api
from clientele.api import exceptions
from tests.generators.api.test_streams_of_events import (
    CODE,
    HOSTILE,
    TOKEN,
    as_json,
    document,
    event,
    item_type,
    read,
    ref,
)

TOKEN_EVENT = event(event={"const": "token"}, data=as_json(ref("Token")))
DONE_EVENT = event(event={"const": "done"})
BUILD_EVENT = {"oneOf": [ref("TokenEvent"), ref("DoneEvent")]}
EVENTS = {"BuildEvent": BUILD_EVENT, "DoneEvent": DONE_EVENT, "TokenEvent": TOKEN_EVENT}

# From "Special Considerations for Server-Sent Events" in OpenAPI 3.2.0
OFFICIAL = {
    **ref("Event"),
    "required": ["event"],
    "oneOf": [
        {"properties": {"event": {"const": "addString"}}},
        {"properties": {"event": {"const": "addInt64"}, "data": {"format": "int64"}}},
        {
            "properties": {
                "event": {"const": "addJson"},
                "data": {
                    "contentMediaType": "application/json",
                    "contentSchema": {
                        "type": "object",
                        "required": ["foo"],
                        "properties": {"foo": {"type": "integer"}},
                    },
                },
            }
        },
    ],
}


def discriminator(client) -> str | None:
    """The field that selects the member of a union."""
    metadata = getattr(item_type(client), "__metadata__", ())
    return metadata[0].discriminator if metadata else None


@pytest.mark.parametrize(
    "item_schema,components,union",
    [
        (OFFICIAL, {}, "BuildEventsEvent"),
        (ref("Official"), {"Official": OFFICIAL}, "Official"),
        ({"allOf": [ref("Event"), {"oneOf": OFFICIAL["oneOf"]}]}, {}, "BuildEventsEvent"),
        (
            ref("Official"),
            {
                "Official": {"allOf": [ref("Event"), {"oneOf": [ref("S"), ref("I"), ref("J")]}]},
                **dict(zip("SIJ", OFFICIAL["oneOf"])),
            },
            "Official",
        ),
    ],
)
def test_the_example_of_the_standard(generate, item_schema: dict, components: dict, union: str) -> None:
    client = generate(document(item_schema, components=components))

    assert item_type(client) == getattr(client.schemas, union)
    assert discriminator(client) == "event"
    string, number, json = read(
        client,
        {"event": "addString", "data": "This data is formatted\nacross two lines", "retry": 5},
        {"event": "addInt64", "data": "1234.5678"},
        {"event": "addJson", "data": '{"foo": 42}'},
    )
    assert (string.event, string.data, string.retry) == ("addString", "This data is formatted\nacross two lines", 5)
    assert (number.event, number.data) == ("addInt64", "1234.5678")
    assert (json.event, json.data.foo) == ("addJson", 42)
    assert len({type(string), type(number), type(json)}) == 3
    assert all(isinstance(item, api.SSEEvent) for item in (string, number, json))


def test_the_components_are_the_items(generate) -> None:
    client = generate(document(ref("BuildEvent"), components=EVENTS))

    token, done = read(client, {"event": "token", "id": "1", "data": {"text": "a"}}, {"event": "done", "data": "bye"})

    assert isinstance(token, client.schemas.TokenEvent)
    assert (token.id, token.data) == ("1", client.schemas.Token(text="a"))
    assert isinstance(done, client.schemas.DoneEvent)
    assert done.data == "bye"
    assert item_type(client) == client.schemas.BuildEvent
    assert discriminator(client) == "event"


def test_only_events_get_the_event_base(generate) -> None:
    client = generate(document(ref("BuildEvent"), components={**EVENTS, "Unused": DONE_EVENT}))

    events = {
        name
        for name, value in vars(client.schemas).items()
        if isinstance(value, type) and issubclass(value, api.SSEEvent)
    }

    assert events == {"TokenEvent", "DoneEvent"}
    assert client.schemas.Unused.__base__ is pydantic.BaseModel


@pytest.mark.parametrize("item_schema", [event(data=as_json(ref("Token"))), ref("Token")])
def test_schemas_without_event_classes_do_not_import_the_runtime(generate, item_schema: dict) -> None:
    client = generate(document(item_schema, components=EVENTS))

    assert not hasattr(client.schemas, "clientele_api")


def test_an_event_that_the_document_does_not_have_raises(generate) -> None:
    client = generate(document(ref("BuildEvent"), components=EVENTS))

    with pytest.raises(exceptions.StreamValidationError):
        read(client, {"event": "other", "data": "x"})


def test_a_union_can_be_in_a_union(generate) -> None:
    components = {
        "AllEvent": {"anyOf": [ref("BuildEvent"), ref("PingEvent")]},
        "PingEvent": event(event={"const": "ping"}),
        **EVENTS,
    }
    client = generate(document(ref("AllEvent"), components=components))

    items = read(client, {"event": "ping"}, {"event": "token", "data": {"text": "a"}})

    assert [type(item) for item in items] == [client.schemas.PingEvent, client.schemas.TokenEvent]
    assert item_type(client) == client.schemas.AllEvent
    assert discriminator(client) == "event"


def test_an_inline_union_can_have_every_kind_of_member(generate) -> None:
    item_schema = {"oneOf": [ref("BuildEvent"), {"oneOf": [event(event={"const": "a"}), event(event={"const": "b"})]}]}
    client = generate(document(item_schema, components=EVENTS))

    items = read(client, {"event": "done"}, {"event": "a"}, {"event": "b"})

    assert [type(item).__name__ for item in items] == ["DoneEvent", "BuildEventsAEvent", "BuildEventsBEvent"]


# The names of inline classes


@pytest.mark.parametrize(
    "first,second,names",
    [
        ({"const": "token"}, {"const": "addString"}, ["BuildEventsTokenEvent", "BuildEventsAddStringEvent"]),
        (
            {"const": "thread.message"},
            {"const": "add-string"},
            ["BuildEventsThreadMessageEvent", "BuildEventsAddStringEvent"],
        ),
        ({"enum": ["start", "stop"]}, {"const": "!"}, ["BuildEventsStartEvent", "BuildEvents2Event"]),
        (
            {"const": "add string"},
            {"const": "add-string"},
            ["BuildEventsAddStringEvent", "BuildEventsAddStringEvent_2"],
        ),
        ({"const": "1"}, {"const": "None"}, None),
    ],
)
def test_the_names_of_inline_events(generate, first: dict, second: dict, names: list | None) -> None:
    client = generate(document({"oneOf": [event(event=first), event(event=second)]}))

    items = read(client, *({"event": schema.get("const") or schema["enum"][-1]} for schema in (first, second)))

    assert [type(item) for item in items] == list(typing.get_args(typing.get_args(client.schemas.BuildEventsEvent)[0]))
    if names:
        assert [type(item).__name__ for item in items] == names


def test_a_component_keeps_its_name(generate) -> None:
    components = {"BuildEventsTokenEvent": TOKEN, "BuildEventsEvent": TOKEN, "BuildEventsEventData": {"type": "string"}}
    inline = event(event={"const": "token"}, data=as_json({**TOKEN, "description": "Inline"}))
    client = generate(document({"oneOf": [inline, DONE_EVENT]}, components=components))

    [item] = read(client, {"event": "token", "data": {"text": "a"}})

    assert type(item) is client.schemas.BuildEventsTokenEvent_2
    assert type(item.data) is client.schemas.BuildEventsEventData_2
    assert item_type(client) == client.schemas.BuildEventsEvent_2
    assert issubclass(client.schemas.BuildEventsTokenEvent, pydantic.BaseModel)


@pytest.mark.parametrize("item_schema", [TOKEN_EVENT, ref("TokenEvent"), ref("Alias"), {"allOf": [ref("TokenEvent")]}])
def test_one_event_with_a_name(generate, item_schema: dict) -> None:
    client = generate(document(item_schema, components={"TokenEvent": TOKEN_EVENT, "Alias": ref("TokenEvent")}))
    name = "BuildEventsTokenEvent" if item_schema is TOKEN_EVENT else "TokenEvent"

    [item] = read(client, {"event": "token", "data": {"text": "a"}})

    assert type(item) is item_type(client) is getattr(client.schemas, name)
    assert item.data == client.schemas.Token(text="a")


# The fields


@pytest.mark.parametrize(
    "data,text,value",
    [
        (as_json(ref("Color")), '"red"', "red"),
        (as_json({"type": "string"}), '"hi"', "hi"),
        (as_json({"type": "integer"}), "3", 3),
        (as_json({"type": "array", "items": ref("Token")}), '[{"text": "a"}]', [{"text": "a"}]),
        (as_json({**TOKEN, "title": "Word"}), '{"text": "a"}', {"text": "a"}),
        (ref("Token"), '{"text": "a"}', {"text": "a"}),
        (as_json({}), '{"a": 1}', {"a": 1}),
        ({"type": "string"}, "not JSON", "not JSON"),
        ({"type": "string", "format": "date-time"}, "today", "today"),
        ({"type": "string", "enum": ["a", "b"]}, "a", "a"),
        ({"const": "[DONE]"}, "[DONE]", "[DONE]"),
    ],
)
@pytest.mark.parametrize("in_component", [True, False])
def test_the_data_of_an_event(generate, data: dict, text: str, value: typing.Any, in_component: bool) -> None:
    schema = event(event={"const": "x"}, data=data)
    client = generate(document(ref("X") if in_component else schema, components={"X": schema}))

    [item] = read(client, {"event": "x", "data": text})

    assert type(item).__name__ == ("X" if in_component else "BuildEventsXEvent")
    assert item.model_dump(mode="json")["data"] == value


def test_a_constant_selects_the_member(generate) -> None:
    client = generate(document({"oneOf": [event(data=as_json(ref("Token"))), event(data={"const": "[DONE]"})]}))

    token, done = read(client, '{"text": "a"}', "[DONE]")

    assert (type(token).__name__, type(done).__name__) == ("BuildEvents1Event", "BuildEvents2Event")
    assert (token.event, done.data) == ("message", "[DONE]")
    assert discriminator(client) is None


def test_a_payload_can_refer_to_the_union(generate) -> None:
    """Aliases and lists need the classes that they refer to when schemas.py is imported."""
    components = {
        "BuildEvent": {"oneOf": [ref("DoneEvent"), ref("HistoryEvent"), ref("RecentEvent")]},
        "History": {"type": "array", "items": ref("BuildEvent")},
        "HistoryEvent": event(event={"const": "history"}, data=as_json(ref("History"))),
        "RecentEvent": event(event={"const": "recent"}, data=as_json({"type": "array", "items": ref("BuildEvent")})),
        "DoneEvent": DONE_EVENT,
    }
    client = generate(document(ref("BuildEvent"), components=components))

    history, recent = read(client, {"event": "history", "data": [{"event": "done"}]}, {"event": "recent", "data": []})

    assert isinstance(history.data[0], client.schemas.DoneEvent)
    assert type(recent.data) is client.schemas.RecentEventData


def test_the_base_class_applies_to_the_payload_only(generate) -> None:
    client = generate(
        document(event(event={"const": "x"}, data=as_json(TOKEN))),
        base_class="tests.generators.api.test_stream_event_classes.Base",
    )

    assert issubclass(client.schemas.BuildEventsEventData, Base)
    assert client.schemas.BuildEventsXEvent.__bases__ == (api.SSEEvent,)


class Base(pydantic.BaseModel):
    pass


# The discriminator


@pytest.mark.parametrize(
    "members",
    [
        [event(event={"const": "a"}, data={"const": "1"}), event(event={"const": "a"}, data={"const": "2"})],
        [event(event={"const": "a"}, data={"const": "1"}), event(data={"const": "2"})],
    ],
)
def test_events_that_have_no_name_of_their_own_get_no_discriminator(generate, members: list) -> None:
    client = generate(document({"oneOf": members}))

    items = read(client, {"event": "a", "data": "1"}, {"event": "a", "data": "2"})

    assert discriminator(client) is None
    assert [item.data for item in items] == ["1", "2"]
    assert type(items[0]) is not type(items[1])


def test_a_union_of_one_event_has_no_discriminator(generate) -> None:
    client = generate(document({"oneOf": [event(data=as_json(ref("Token")))]}))

    [item] = read(client, '{"text": "a"}')

    assert item.data == client.schemas.Token(text="a")
    assert item_type(client) == client.schemas.BuildEventsEvent


@pytest.mark.parametrize("next_to_a_reference", [True, False])
def test_the_names_can_be_in_the_mapping_of_the_discriminator(generate, next_to_a_reference: bool) -> None:
    text = event(event={"type": "string"}, data={"type": "string"})
    union = {
        "oneOf": [ref("First"), ref("Second")],
        "discriminator": {"propertyName": "event", "mapping": {"one": "#/components/schemas/First"}},
        **(ref("Event") if next_to_a_reference else {}),
    }
    client = generate(document(ref("Union"), components={"Union": union, "First": text, "Second": text}))

    items = read(client, {"event": "one", "data": "a"}, {"event": "Second", "data": "b"})

    assert [type(item) for item in items] == [client.schemas.First, client.schemas.Second]
    assert discriminator(client) == "event"


@pytest.mark.parametrize("named", [True, False])
def test_a_payload_can_have_its_own_discriminator(generate, named: bool) -> None:
    """pydantic needs a `Literal` in each member, and the document has the values only in the mapping."""
    union = {
        "oneOf": [ref("Delta"), ref("Usage")],
        "discriminator": {"propertyName": "kind", "mapping": {"d": "#/components/schemas/Delta"}},
    }
    kind = {"type": "object", "properties": {"kind": {"type": "string"}}}
    envelope = event(data=as_json(union), **({"event": {"const": "x"}} if named else {}))
    client = generate(document(ref("Item"), components={"Item": envelope, "Delta": kind, "Usage": kind}))

    items = read(client, *({"event": "x", "data": {"kind": value}} for value in ("d", "Usage")))

    data = [item.data for item in items] if named else items
    assert [type(value) for value in data] == [client.schemas.Delta, client.schemas.Usage]


# Properties next to a union


def test_a_component_gets_a_class_of_its_own_if_the_union_adds_to_it(generate) -> None:
    components = {"First": event(event={"const": "first"}), "Second": TOKEN_EVENT}
    item_schema = {**event(data=as_json(ref("Token"))), "oneOf": [ref("First"), ref("Second")]}
    client = generate(document(item_schema, components=components))

    first, second = read(client, {"event": "first", "data": {"text": "a"}}, {"event": "token", "data": {"text": "b"}})

    assert first.data == client.schemas.Token(text="a")
    assert type(first) is client.schemas.BuildEventsFirstEvent
    assert type(second) is client.schemas.Second


def test_a_component_can_be_an_event_here_and_a_payload_there(generate) -> None:
    doc = document({"oneOf": [ref("Message"), DONE_EVENT]}, components={"Message": event(data=as_json(ref("Token")))})
    doc["paths"]["/other"] = {
        "get": {
            "operationId": "other",
            "responses": {"200": {"description": "", "content": {"text/event-stream": {"itemSchema": ref("Message")}}}},
        }
    }
    client = generate(doc)

    [message] = read(client, '{"text": "a"}')

    assert type(message) is client.schemas.Message
    assert typing.get_type_hints(client.other)["return"] == api.Stream[client.schemas.Token]


@pytest.mark.parametrize("nullable", [True, False])
@pytest.mark.parametrize(
    "item_schema",
    [
        {"oneOf": [ref("TokenEvent"), ref("Token")]},
        ref("Mixed"),
        event(data=as_json({"oneOf": [ref("BuildEvent"), ref("Token")]})),
    ],
)
def test_an_event_of_another_stream_can_be_in_a_payload(generate, item_schema: dict, nullable: bool) -> None:
    """The runtime doesn't accept a union of events and other types as the item of a stream."""
    components = {**EVENTS, "Mixed": {"oneOf": [ref("TokenEvent"), ref("Token")]}}
    doc = document({**item_schema, **({"nullable": True} if nullable else {})}, components=components)
    content = {"text/event-stream": {"itemSchema": ref("BuildEvent")}}
    doc["paths"]["/other"] = {
        "get": {"operationId": "other", "responses": {"200": {"description": "", "content": content}}}
    }
    client = generate(doc)

    [token] = read(client, '{"text": "a"}')

    assert token.root == client.schemas.Token(text="a")
    other = typing.get_type_hints(client.other, include_extras=True)["return"]
    assert other == api.Stream[client.schemas.BuildEvent]


@pytest.mark.parametrize(
    "components",
    [
        {"Loop": {"oneOf": [ref("Loop"), ref("DoneEvent")]}},
        {"Loop": {"oneOf": [ref("Other"), ref("DoneEvent")]}, "Other": {"oneOf": [ref("Loop"), ref("DoneEvent")]}},
        {"Loop": {"properties": {"event": {}}, "oneOf": [{"allOf": [ref("Loop")]}]}},
        {"Loop": event(data=ref("Text")), "Text": {"oneOf": [ref("Text"), {"type": "string"}]}},
    ],
)
def test_a_schema_that_contains_itself_never_stops_the_generator(monkeypatch, generate, components: dict) -> None:
    monkeypatch.setattr("importlib.import_module", lambda name: name)  # Python can't define these aliases

    assert generate(document(ref("Loop"), components={**components, "DoneEvent": DONE_EVENT}))


# Types


def test_type_checkers_know_the_data_of_an_event(generate, tmp_path) -> None:
    client = generate(document(ref("BuildEvent"), components=EVENTS))
    package = client.__name__.partition(".")[0]
    script = tmp_path / "script.py"
    script.write_text(
        "import typing\n"
        f"from {package} import client, schemas\n"
        "for event in client.build_events():\n"
        "    typing.assert_type(event, schemas.TokenEvent | schemas.DoneEvent)\n"
        "    if isinstance(event, schemas.TokenEvent):\n"
        "        typing.assert_type(event.data, schemas.Token)\n"
    )

    output, errors, _ = mypy_api.run(["--config-file=", "--no-incremental", str(tmp_path / package), str(script)])
    assert output.startswith("Success"), output + errors
    checked = subprocess.run(
        [sys.executable, "-m", "ty", "check", "--project", str(tmp_path), "--python", sys.executable],
        capture_output=True,
        text=True,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr


# Text from the document


@pytest.mark.parametrize("text", HOSTILE)
@pytest.mark.parametrize("in_component", [True, False])
def test_the_text_of_an_event_never_becomes_code(generate, text: str, in_component: bool) -> None:
    members = [
        {**event(event={"const": text}, data={"const": text}), "title": text},
        event(event={"enum": ["other", f"{text}2"]}, data=as_json({**TOKEN, "title": text})),
    ]
    item_schema = {"oneOf": [ref("First"), ref("Second")] if in_component else members}
    client = generate(document(item_schema, components=dict(zip(("First", "Second"), members))))

    event_types = typing.get_args(typing.get_args(client.schemas.BuildEventsEvent)[0])

    first, second = (typing.get_type_hints(event_type)["event"] for event_type in event_types)
    assert typing.get_args(first) == (text,)
    assert typing.get_args(second) == ("other", f"{text}2")
    assert typing.get_args(typing.get_type_hints(event_types[0])["data"]) == (text,)
    if text == CODE:
        assert [type(item) for item in read(client, {"event": text, "data": text})] == [event_types[0]]
