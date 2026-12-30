"""
Find the streams in an OpenAPI document, and choose the type of their items.

A media type object describes a stream with `itemSchema`, which is the schema of one item.
"""

import dataclasses
import functools
import typing

import cicerone

from clientele.generators.shared import schemas, utils

EVENT_STREAM = "text/event-stream"
SENTINEL = "x-speakeasy-sse-sentinel"

# The media types that the runtime can read, with the `streaming_response` argument for each.
# If a response has several of them, the first one here is used.
STREAM_MEDIA_TYPES = {
    EVENT_STREAM: "clientele_api.SSE()",
    "application/jsonl": "True",
    "application/x-ndjson": "True",
    "application/ndjson": "True",
    "application/x-jsonlines": "True",
}

# The fields of a server-sent event
_EVENT_FIELDS = {"data", "event", "id", "retry"}
# The keywords that say what a schema is made of
_STRUCTURE = ("ref", "all_of", "one_of", "any_of", "properties")

ResponsesByCode = cicerone.Responses | dict[str, cicerone.Response]


@dataclasses.dataclass(frozen=True)
class StreamResponse:
    """The response that a function reads as a stream."""

    media_type: str
    item_schema: cicerone.Schema
    # The data of the event that ends the stream
    sentinel: str | None = None

    @property
    def streaming_response(self) -> str:
        """The Python source of the decorator argument."""
        if self.sentinel is not None:
            return f"clientele_api.SSE(sentinel={self.sentinel!r})"
        return STREAM_MEDIA_TYPES[self.media_type]


@dataclasses.dataclass(frozen=True)
class Responses:
    """The responses of an operation, divided between the functions that read them."""

    stream: StreamResponse | None
    # For the function that reads the full body, or None if the operation doesn't need one
    others: ResponsesByCode | None
    # Each stream that no function reads
    unread: list[str]


@dataclasses.dataclass(frozen=True)
class Envelope:
    """A server-sent event, as `itemSchema` describes it."""

    # The values of `event` that the document allows. Empty if it doesn't say
    names: tuple[str, ...]
    # The schema of the JSON in `data`, or None if `data` is text
    payload: cicerone.Schema | None
    # The only text that `data` can have
    constant: str | None
    has_data: bool = dataclasses.field(compare=False)
    # The component that describes this event, and nothing more or less
    component: str | None = dataclasses.field(compare=False)


@dataclasses.dataclass(frozen=True)
class EventUnion:
    """An item that is one of several server-sent events."""

    members: "tuple[Envelope | EventUnion, ...]"
    component: str | None = dataclasses.field(compare=False)


def _events(event: Envelope | EventUnion) -> list[Envelope]:
    """An event, or the events of a union and of the unions in it."""
    if isinstance(event, Envelope):
        return [event]
    return [each for member in event.members for each in _events(member)]


def _member_components(event: Envelope | EventUnion) -> set[str]:
    """The components that the alias of a union refers to."""
    if isinstance(event, Envelope):
        return set()
    return {
        name
        for member in event.members
        for name in ([member.component] if member.component is not None else _member_components(member))
    }


def read_responses(spec: cicerone.OpenAPI, responses: ResponsesByCode) -> Responses:
    """
    Select the stream of an operation from its responses.

    The first success response with a stream is used, and in it the first media type of `STREAM_MEDIA_TYPES`.
    """
    followed = {code: utils.follow(response, spec) for code, response in responses.items()}
    success = [code for code in followed if code.startswith("2")]
    success = success or [code for code in followed if code.upper() == "DEFAULT"]
    streams = [
        (code, media_type)
        for code, response in followed.items()
        for media_type, details in response.content.items()
        if _has_item_schema(details)
    ]
    readable = [(code, name) for code, name in streams if code in success and _essence(name) in STREAM_MEDIA_TYPES]
    if not readable:
        return Responses(None, responses, [_describe(*each) for each in streams])

    preference = list(STREAM_MEDIA_TYPES)
    code = readable[0][0]
    media_type = min((name for c, name in readable if c == code), key=lambda name: preference.index(_essence(name)))
    details = followed[code].content[media_type]
    sentinel = details.extensions.get(SENTINEL) if _essence(media_type) == EVENT_STREAM else None

    others = _without_sequences(followed)
    return Responses(
        stream=StreamResponse(
            media_type=_essence(media_type),
            item_schema=_as_schema(details.item_schema),
            sentinel=sentinel if isinstance(sentinel, str) else None,
        ),
        others=others if any(others[code].content for code in success if code in others) else None,
        unread=[_describe(*each) for each in streams if each != (code, media_type)],
    )


def _describe(code: str, media_type: str) -> str:
    return f"{media_type} of response {code}"


def _essence(media_type: str) -> str:
    """A media type without its parameters, such as `; charset=utf-8`."""
    return media_type.partition(";")[0].strip().lower()


def _has_item_schema(details: cicerone.MediaType) -> bool:
    # `itemSchema: null` says nothing about the items, but the content is still a stream
    return "item_schema" in details.model_fields_set


def has_only_item_schema(details: cicerone.MediaType) -> bool:
    """True if a media type object has the schema of each item of the content, and not of all of it."""
    return _has_item_schema(details) and details.schema_ is None


def _without_sequences(responses: ResponsesByCode) -> dict[str, cicerone.Response]:
    """The responses without each content that is a series of items, and without those that have no other content."""
    others = {}
    for code, response in responses.items():
        rest = {
            media_type: details
            for media_type, details in response.content.items()
            if _essence(media_type) not in STREAM_MEDIA_TYPES
            and _essence(media_type) != "multipart/mixed"
            and not _essence(media_type).endswith("json-seq")
            and not has_only_item_schema(details)
        }
        if rest or not response.content:
            others[code] = response.model_copy(update={"content": rest})
    return others


def _as_schema(schema: utils.AnySchema | None) -> cicerone.Schema:
    """From OpenAPI 3.1, `true` is a schema too, and means the same as `{}`."""
    return schema if isinstance(schema, cicerone.Schema) else cicerone.Schema()


def _simplify(schema: cicerone.Schema, spec: cicerone.OpenAPI) -> tuple[cicerone.Schema, bool]:
    """
    The schema inside combinations of one schema, and True if one of them allows null.

    A union of scalars that are the same in Python, such as two formats of a string, is one of them.
    """
    nullable = False
    while True:
        nullable = nullable or utils.is_optional(schema)
        combinations = [each for each in (schema.all_of, schema.one_of, utils.union_members(schema)) if each]
        if len(combinations) != 1 or schema.ref or schema.properties or schema.required:
            return schema, nullable
        members = [_as_schema(member) for member in combinations[0]]
        if len(members) > 1 and (schema.all_of or not _is_one_scalar(members, spec)):
            return schema, nullable
        schema = members[0]


def _is_one_scalar(members: list[cicerone.Schema], spec: cicerone.OpenAPI) -> bool:
    return (
        not members[0].ref
        and utils.single_type(members[0]) in schemas.SCALAR_TYPES
        and len({utils.get_type(member, spec) for member in members}) == 1
    )


def _merge(base: cicerone.Schema, extra: cicerone.Schema) -> cicerone.Schema:
    """Two schemas as one, as `allOf` does. A property that is in both gets the keywords of both."""
    keywords = {name: getattr(extra, name) for name in cicerone.Schema.model_fields if name in extra.model_fields_set}
    if base.properties and extra.properties:
        properties = dict(base.properties)
        for name, schema in extra.properties.items():
            known = properties.get(name)
            if isinstance(known, cicerone.Schema) and isinstance(schema, cicerone.Schema) and not schema.ref:
                schema = _merge(known, schema)
            properties[name] = schema
        keywords["properties"] = properties
    return base.model_copy(update=keywords)


def _union_members(schema: cicerone.Schema) -> list[cicerone.Schema]:
    """The members of a union, without `null`."""
    members = [_as_schema(member) for member in schema.one_of or utils.union_members(schema)]
    return [member for member in members if member.types != [utils.DataType.NULL]]


def _without_null(schema: cicerone.Schema) -> cicerone.Schema:
    """The only member of a union apart from `null`. Any other schema stays as it is."""
    members = _union_members(schema)
    return members[0] if len(members) == 1 else schema


class Components:
    """The component schemas, by name, and what a reference points to."""

    def __init__(self, spec: cicerone.OpenAPI) -> None:
        self.spec = spec
        self.schemas = {name: utils.usable_schema(schema, spec) for name, schema in spec.components.schemas.items()}

    def name(self, ref: str | None) -> str | None:
        """The name of the component that a reference points to. None if it points to anything else."""
        component = self.spec.component_name(ref) if ref else None
        return component[1] if component and component[0] == "schemas" and component[1] in self.schemas else None

    def target(self, schema: cicerone.Schema) -> cicerone.Schema:
        """What a schema with a reference points to."""
        name = self.name(schema.ref)
        return self.schemas[name] if name else utils.usable_schema(schema, self.spec)


class EventReader:
    """Finds the parts of a server-sent event in the schema of an item. It writes nothing."""

    def __init__(self, components: Components) -> None:
        self.components = components
        self._read_component = functools.cache(
            lambda name: self._read_event(components.schemas[name], name, {}, frozenset([name]))
        )

    def read(self, schema: cicerone.Schema) -> Envelope | EventUnion | None:
        """The event, or the union of events, that a schema describes. None if it describes something else."""
        return self._read(schema, {}, frozenset())

    def _read(
        self, schema: cicerone.Schema, inherited: schemas.Properties, seen: frozenset[str]
    ) -> Envelope | EventUnion | None:
        component = self._component(schema)
        if component in seen:
            return None
        event = self._read_event(schema, component, inherited, seen)
        if event is None or component is None or not (inherited or seen):
            return event
        # The properties next to the union can add something that the class of the component doesn't have
        alone = self._read_component(component)
        return alone if alone == event else dataclasses.replace(event, component=None)

    def _read_event(
        self, schema: cicerone.Schema, component: str | None, inherited: schemas.Properties, seen: frozenset[str]
    ) -> Envelope | EventUnion | None:
        visited = set(seen)
        resolved = _merge(
            cicerone.Schema().model_copy(update={"properties": inherited}), self._resolve(schema, visited)
        )
        properties = resolved.properties
        if union := _union_members(resolved):
            members = [self._read(member, properties, frozenset(visited)) for member in union]
            known = [member for member in members if member is not None]
            return EventUnion(tuple(known), component) if len(known) == len(members) else None
        if properties.keys() <= _EVENT_FIELDS and properties.keys() & {"data", "event"}:
            payload, constant = self._data(_as_schema(properties.get("data")))
            names = self._names(_as_schema(properties.get("event")))
            return Envelope(names, payload, constant, has_data="data" in properties, component=component)
        return None

    def _component(self, schema: cicerone.Schema) -> str | None:
        """The component that a schema refers to, if the schema adds nothing to it."""
        component, seen = None, set()
        while True:
            structure = [keyword for keyword in _STRUCTURE if getattr(schema, keyword)]
            if structure == ["ref"] and (name := self.components.name(schema.ref)):
                if name in seen:
                    return None
                seen.add(name)
                component, schema = name, self.components.schemas[name]
            elif structure == ["all_of"] and len(schema.all_of) == 1 and component is None:
                schema = _as_schema(schema.all_of[0])
            else:
                return component

    def _names(self, event: cicerone.Schema) -> tuple[str, ...]:
        resolved = self._resolve(_without_null(event), set())
        return tuple(dict.fromkeys(value for value in _constants(resolved) if isinstance(value, str)))

    def _resolve(self, schema: cicerone.Schema, visited: set[str]) -> cicerone.Schema:
        """
        A schema with everything that it gets from `$ref` and `allOf`.

        The components that it uses, and its other references, are added to `visited`. One that is there
        already adds nothing.
        """
        parts = [_as_schema(part) for part in schema.all_of]
        if schema.ref:
            key = self.components.name(schema.ref) or schema.ref
            if key not in visited:
                visited.add(key)
                parts.insert(0, self.components.target(schema))
        resolved = cicerone.Schema()
        for part in parts:
            resolved = _merge(resolved, self._resolve(part, visited))
        return _merge(resolved, schema).model_copy(update={"ref": None, "all_of": []})

    def _data(self, data: cicerone.Schema) -> tuple[cicerone.Schema | None, str | None]:
        """The `payload` and the `constant` of an event."""
        resolved = self._resolve(_without_null(data), set())
        if resolved.content_schema is not None:
            return _as_schema(resolved.content_schema), None
        if _is_json(resolved.content_media_type):
            return cicerone.Schema(), None
        if not self._is_text(data, frozenset()):
            return data, None
        return None, resolved.const if isinstance(resolved.const, str) else None

    def _is_text(self, schema: cicerone.Schema, seen: frozenset[str]) -> bool:
        """True for a string. The standard says `data` is one, so a schema that doesn't say what it is counts too."""
        visited = set(seen)
        resolved = self._resolve(schema, visited)
        if members := _union_members(resolved):
            return all(self._is_text(member, frozenset(visited)) for member in members)
        if resolved.types:
            return utils.single_type(resolved) == utils.DataType.STRING
        return all(isinstance(value, str) for value in _constants(resolved)) and not (
            resolved.properties or resolved.items or resolved.additional_properties
        )


def _constants(schema: cicerone.Schema) -> list[typing.Any]:
    """The only values that a schema permits. Empty if it doesn't say."""
    return [schema.const] if schema.has_const else schema.enum or []


def _is_json(media_type: str | None) -> bool:
    if media_type is None:
        return False
    return _essence(media_type) == "application/json" or _essence(media_type).endswith("+json")


def _has_class(event: Envelope | EventUnion) -> bool:
    """True if the item is the event, and not only its data."""
    return isinstance(event, EventUnion) or bool(event.names)


class ItemTypes:
    """Gives the Python type of the items of a stream, and writes the classes that it needs to schemas.py."""

    def __init__(
        self,
        spec: cicerone.OpenAPI,
        schemas_generator: schemas.SchemasGenerator,
        streams: list[StreamResponse],
    ) -> None:
        self.schemas_generator = schemas_generator
        self.spec = spec
        self.components = Components(spec)
        self.reader = EventReader(self.components)
        # What writes the classes that other classes refer to by name, until those are written
        self._postponed: list[typing.Callable[[], None]] = []
        self.has_event_classes = False
        for stream in streams:
            event = self.reader.read(stream.item_schema) if stream.media_type == EVENT_STREAM else None
            if event is not None and _has_class(event):
                self.has_event_classes = True
                self._register(event)

    def item_type(self, stream: StreamResponse, func_name: str) -> str:
        """The type of an item, as client.py names it."""
        name = utils.class_name_titled(func_name)
        if stream.media_type == EVENT_STREAM:
            item_type = self._event_type(stream.item_schema, name)
        else:
            item_type = self._json_type(stream.item_schema, f"{name}Item")
        self.write_postponed()
        return utils.resolve_forward_refs_for_client(item_type)

    def write_postponed(self) -> None:
        """Write the payloads of the events, after everything that they can refer to."""
        while self._postponed:
            self._postponed.pop(0)()

    def _event_type(self, schema: cicerone.Schema, name: str) -> str:
        """
        The type of a server-sent event.

        It is a subclass of `SSEEvent` if the document says what is in `event`. If not, it is the payload,
        or `ServerSentEvent` if the data is text.
        """
        event = self.reader.read(schema)
        if event is not None and _has_class(event):
            return f'"{self._event_class(event, name, number=1)}"'
        assert not isinstance(event, EventUnion)
        # A schema that doesn't describe an event is the payload. That isn't what the standard says, but it is clear
        payload = schema if event is None else event.payload
        if payload is None:
            return "clientele_api.ServerSentEvent"
        item_type = self._json_type(payload, f"{name}EventData")
        if self._has_event(payload, frozenset()):
            # Because of another stream. The runtime refuses a union of events and other types
            root_type = utils.remove_forward_ref_quotes(item_type)
            return self._root_model(f"{name}EventData", ("data", payload), root_type, nullable=False)
        return item_type

    def _has_event(self, schema: cicerone.Schema, seen: frozenset[str]) -> bool:
        """True if the type of a schema is an `SSEEvent` class, or a union with one."""
        if schema.ref:
            name = self.components.name(schema.ref) or schema.ref
            if name in self.schemas_generator.component_writers:
                return True
            return name not in seen and self._has_event(self.components.target(schema), seen | {name})
        return any(self._has_event(member, seen) for member in _union_members(_simplify(schema, self.spec)[0]))

    def _register(self, event: Envelope | EventUnion) -> None:
        """Tell the schemas generator which components are events, before it writes the components."""
        if event.component is not None:
            class_name = utils.class_name_titled(event.component)
            self.schemas_generator.component_writers[event.component] = schemas.ComponentWriter(
                write=functools.partial(self._write_event, event, class_name, class_name),
                refers_to={utils.class_name_titled(name) for name in _member_components(event)},
            )
        for member in event.members if isinstance(event, EventUnion) else ():
            self._register(member)

    def _event_class(self, event: Envelope | EventUnion, owner: str, number: int) -> str:
        """The class of an event, or the alias of a union of them. An inline one is written, and gets its name here."""
        if event.component is not None:
            return utils.class_name_titled(event.component)
        label = ""
        if isinstance(event, Envelope):
            label = utils.class_name_titled(event.names[0]) if event.names else ""
            label = label or str(number)
        class_name, is_new = self._claim(f"{owner}{label}Event", dataclasses.asdict(event))
        if is_new:
            self._write_event(event, class_name, owner)
        return class_name

    def _write_event(self, event: Envelope | EventUnion, class_name: str, owner: str) -> None:
        if isinstance(event, EventUnion):
            self._write_event_union(event, class_name, owner)
            return
        lines = []
        if names := self._event_names(event):
            lines.append(f"    event: typing.Literal[{', '.join(map(repr, names))}]\n")
        if event.payload is not None:
            default_name = f"{owner}Data" if event.component else f"{owner}EventData"
            payload = utils.remove_forward_ref_quotes(self._json_type(event.payload, default_name))
            lines.append(f"    data: pydantic.Json[{payload}]\n")
        elif event.constant is not None:
            lines.append(f"    data: typing.Literal[{event.constant!r}]\n")
        elif event.has_data:
            lines.append("    data: str\n")
        self.schemas_generator.write_class(class_name, "".join(lines), base="clientele_api.SSEEvent")

    def _write_event_union(self, union: EventUnion, class_name: str, owner: str) -> None:
        members = [self._event_class(member, owner, number) for number, member in enumerate(union.members, 1)]
        union_type = utils.union_for_py_ver(members)
        names = [self._event_names(event) for event in _events(union)]
        values = [value for each in names for value in each]
        if len(members) > 1 and all(names) and len(values) == len(set(values)):
            union_type = f'typing.Annotated[{union_type}, pydantic.Field(discriminator="event")]'
        self.schemas_generator.write_type_alias(class_name, union_type)

    def _event_names(self, event: Envelope) -> typing.Sequence[str]:
        """The values of `event`, which can also be in the discriminator of a union."""
        if event.names or event.component is None:
            return event.names
        tags = self.schemas_generator.discriminator_tags.get(utils.class_name_titled(event.component), {})
        return tags.get("event", ())

    def _json_type(self, schema: cicerone.Schema, default_name: str) -> str:
        """
        The type of a JSON value, with the name of a class as a forward reference.

        The runtime validates only models and unions, so all other types get a `RootModel`.
        """
        value, nullable = _simplify(schema, self.spec)
        target = self._follow(value)
        if target is None or schemas.value_type(target, self.spec) == "typing.Any":
            return "typing.Any"

        component = utils.component_class(value.ref, self.spec)
        if value.ref and not component:
            value = target
        name = (utils.class_name_titled(value.title) if value.title else "") or default_name
        if component:
            if target.enum or schemas.value_type(target, self.spec):
                return self._root_model(default_name, schema, component, nullable)
            class_name = component
        elif (
            value.all_of
            or value.one_of
            or utils.union_members(value)
            or value.properties
            or utils.single_type(value) == utils.DataType.ARRAY
        ):
            class_name, is_new = self._claim(name, schema)
            if is_new:
                self._postpone(self.schemas_generator.write_schema, class_name, value, inline=True)
        else:
            plain_type = schemas.value_type(value, self.spec) or utils.get_type(value, self.spec)
            return self._root_model(name, schema, plain_type, nullable)
        return utils.union_for_py_ver([f'"{class_name}"', "None"]) if nullable else f'"{class_name}"'

    def _follow(self, schema: cicerone.Schema) -> cicerone.Schema | None:
        """The schema that a `$ref` leads to, or None if it leads to itself."""
        seen = set()
        while schema.ref:
            if schema.ref in seen:
                return None
            seen.add(schema.ref)
            schema, _ = _simplify(self.components.target(schema), self.spec)
        return schema

    def _root_model(self, name: str, source: typing.Any, root_type: str, nullable: bool) -> str:
        """A forward reference to the `RootModel` of a source (see `_claim`)."""
        if nullable:
            root_type = utils.union_for_py_ver([utils.strip_none_from_type(root_type), "None"])
        class_name, is_new = self._claim(name, source)
        if is_new:
            self._postpone(self.schemas_generator.write_root_model, class_name, root_type)
        return f'"{class_name}"'

    def _postpone(self, write: typing.Callable[..., None], *arguments: typing.Any, **options: typing.Any) -> None:
        self._postponed.append(functools.partial(write, *arguments, **options))

    def _claim(self, name: str, source: typing.Any) -> tuple[str, bool]:
        """
        The name for the class of a schema, and True if nothing has that name yet.

        The class of an equal schema is used again. A name that another schema has gets a number.
        """
        generator = self.schemas_generator
        class_name, number = name, 2
        while class_name in generator.sources or class_name in generator.schemas:
            if generator.sources.get(class_name) == source and class_name not in generator.plain_types:
                return class_name, False
            class_name, number = f"{name}_{number}", number + 1
        generator.sources[class_name] = source
        return class_name, True
