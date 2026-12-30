"""
Find the streams in an OpenAPI document, and choose the type of their items.

A media type object describes a stream with `itemSchema`, which is the schema of one item.
"""

import dataclasses
import functools
import typing

from cicerone.spec import openapi_spec as cicerone_openapi_spec

from clientele.generators import cicerone_compat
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
_COMBINATIONS = ("allOf", "oneOf", "anyOf")
_KEYWORD_TYPES = {
    "$ref": str,
    "title": str,
    # The values that Python can have in a `Literal`
    "const": (str, int, type(None)),
    "properties": dict,
    "discriminator": dict,
    "required": list,
    "enum": list,
    **dict.fromkeys(_COMBINATIONS, list),
}


@dataclasses.dataclass(frozen=True)
class StreamResponse:
    """The response that a function reads as a stream."""

    media_type: str
    item_schema: dict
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
    others: dict | None
    # Each stream that no function reads
    unread: list[str]


@dataclasses.dataclass(frozen=True)
class Envelope:
    """A server-sent event, as `itemSchema` describes it."""

    # The values of `event` that the document allows. Empty if it doesn't say
    names: tuple[str, ...]
    # The schema of the JSON in `data`, or None if `data` is text
    payload: dict | None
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


def read_responses(spec: cicerone_openapi_spec.OpenAPISpec, responses: dict) -> Responses:
    """
    Select the stream of an operation from its responses.

    The first success response with a stream is used, and in it the first media type of `STREAM_MEDIA_TYPES`.
    """
    # The value of an extension, such as `x-codes`, can be anything
    contents = {code: _content(spec, response) for code, response in responses.items() if isinstance(response, dict)}
    success = [code for code in contents if code.startswith("2")]
    success = success or [code for code in contents if code.upper() == "DEFAULT"]
    streams = [
        (code, media_type)
        for code, content in contents.items()
        for media_type, details in content.items()
        if isinstance(details, dict) and "itemSchema" in details
    ]
    readable = [(code, name) for code, name in streams if code in success and _essence(name) in STREAM_MEDIA_TYPES]
    if not readable:
        return Responses(None, responses, [_describe(*each) for each in streams])

    preference = list(STREAM_MEDIA_TYPES)
    code = readable[0][0]
    media_type = min((name for c, name in readable if c == code), key=lambda name: preference.index(_essence(name)))
    details = contents[code][media_type]
    sentinel = details.get(SENTINEL) if _essence(media_type) == EVENT_STREAM else None

    others = _without_sequences(contents)
    return Responses(
        stream=StreamResponse(
            media_type=_essence(media_type),
            item_schema=read_schema(details["itemSchema"], spec.components.schemas),
            sentinel=sentinel if isinstance(sentinel, str) else None,
        ),
        others=others if any(others[code]["content"] for code in success if code in others) else None,
        unread=[_describe(*each) for each in streams if each != (code, media_type)],
    )


def _describe(code: str, media_type: str) -> str:
    return f"{media_type} of response {code}"


def _content(spec: cicerone_openapi_spec.OpenAPISpec, response: dict) -> dict:
    if ref := response.get("$ref"):
        response = utils.get_response_from_ref(spec=spec, ref=ref)
    return response.get("content") or {}


def _essence(media_type: str) -> str:
    """A media type without its parameters, such as `; charset=utf-8`."""
    return media_type.partition(";")[0].strip().lower()


def has_only_item_schema(details: typing.Any) -> bool:
    """True if a media type object has the schema of each item of the content, and not of all of it."""
    return isinstance(details, dict) and "itemSchema" in details and "schema" not in details


def _without_sequences(contents: dict[str, dict]) -> dict[str, dict]:
    """The responses without each content that is a series of items, and without those that have no other content."""
    responses = {}
    for code, content in contents.items():
        rest = {
            media_type: details
            for media_type, details in content.items()
            if _essence(media_type) not in STREAM_MEDIA_TYPES
            and _essence(media_type) != "multipart/mixed"
            and not _essence(media_type).endswith("json-seq")
            and not has_only_item_schema(details)
        }
        if rest or not content:
            responses[code] = {"content": rest}
    return responses


def read_schema(node: typing.Any, components: typing.Container[str]) -> dict:
    """
    A schema that the rest of the generator can use. In it, every schema is a dict.

    From OpenAPI 3.1, `true` is a schema too, and means the same as `{}`. These are left out: a reference
    to anything but a component, and a keyword with a value that isn't allowed or that Python can't express.
    """
    if not isinstance(node, dict):
        return {}
    schema = {
        keyword: value for keyword, value in node.items() if isinstance(value, _KEYWORD_TYPES.get(keyword, object))
    }
    if "$ref" in schema and utils.schema_ref(schema["$ref"]) not in components:
        del schema["$ref"]
    for keyword in _COMBINATIONS:
        if keyword in schema:
            schema[keyword] = [read_schema(member, components) for member in schema[keyword]]
    for keyword in ("items", "contentSchema"):
        if keyword in schema:
            schema[keyword] = read_schema(schema[keyword], components)
    if "properties" in schema:
        schema["properties"] = {name: read_schema(value, components) for name, value in schema["properties"].items()}
    if isinstance(schema.get("additionalProperties"), dict):
        schema["additionalProperties"] = read_schema(schema["additionalProperties"], components)
    return schema


def _simplify(schema: dict, *, use_limits: bool) -> tuple[dict, bool]:
    """
    The schema inside combinations of one schema, and True if one of them allows null.

    A union of scalars that are the same in Python, such as two formats of a string, is one of them.
    """
    nullable = False
    while True:
        nullable = nullable or bool(schema.get("nullable"))
        combinations = [keyword for keyword in _COMBINATIONS if schema.get(keyword)]
        if len(combinations) != 1 or any(schema.get(keyword) for keyword in ("$ref", "properties", "required")):
            return schema, nullable
        members = schema[combinations[0]]
        if len(members) > 1 and not (
            combinations[0] != "allOf"
            and members[0].get("type") in schemas.SCALAR_TYPES
            and len({utils.get_type(member, use_limits=use_limits) for member in members}) == 1
        ):
            return schema, nullable
        schema = members[0]


def _merge(base: dict, extra: dict) -> dict:
    """Two schemas as one, as `allOf` does. A property that is in both gets the keywords of both."""
    merged = {**base, **extra}
    if "properties" in base and "properties" in extra:
        properties = dict(base["properties"])
        for name, schema in extra["properties"].items():
            properties[name] = schema if "$ref" in schema else {**properties.get(name, {}), **schema}
        merged["properties"] = properties
    return merged


def _union_members(schema: dict) -> list[dict]:
    """The members of a union, without `null`."""
    members = schema.get("oneOf") or schema.get("anyOf") or []
    return [member for member in members if member.get("type") != "null"]


def _without_null(schema: dict) -> dict:
    """The only member of a union apart from `null`. Any other schema stays as it is."""
    members = _union_members(schema)
    return members[0] if len(members) == 1 else schema


class EventReader:
    """Finds the parts of a server-sent event in the schema of an item. It writes nothing."""

    def __init__(self, components: dict[str, dict]) -> None:
        self.components = components
        self._read_component = functools.cache(lambda name: self._read({"$ref": name}, {}, frozenset()))

    def read(self, schema: dict) -> Envelope | EventUnion | None:
        """The event, or the union of events, that a schema describes. None if it describes something else."""
        return self._read(schema, {}, frozenset())

    def _read(self, schema: dict, inherited: dict, seen: frozenset[str]) -> Envelope | EventUnion | None:
        component = self._component(schema)
        if component in seen:
            return None
        visited = set(seen)
        resolved = _merge({"properties": inherited}, self._resolve(schema, visited))
        properties = resolved["properties"]
        event: Envelope | EventUnion
        if union := _union_members(resolved):
            members = [self._read(member, properties, frozenset(visited)) for member in union]
            known = [member for member in members if member is not None]
            if len(known) < len(members):
                return None
            event = EventUnion(tuple(known), component)
        elif properties.keys() <= _EVENT_FIELDS and properties.keys() & {"data", "event"}:
            payload, constant = self._data(properties.get("data", {}))
            names = self._names(properties.get("event", {}))
            event = Envelope(names, payload, constant, has_data="data" in properties, component=component)
        else:
            return None
        if component is None or not (inherited or seen):
            return event
        # The properties next to the union can add something that the class of the component doesn't have
        alone = self._read_component(component)
        return alone if alone == event else dataclasses.replace(event, component=None)

    def _component(self, schema: dict) -> str | None:
        """The component that a schema refers to, if the schema adds nothing to it."""
        component, seen = None, set()
        while True:
            structure = [key for key in ("$ref", *_COMBINATIONS, "properties") if schema.get(key)]
            if structure == ["$ref"]:
                name = utils.schema_ref(schema["$ref"])
                if name in seen:
                    return None
                seen.add(name)
                component, schema = name, self.components[name]
            elif structure == ["allOf"] and len(schema["allOf"]) == 1 and component is None:
                schema = schema["allOf"][0]
            else:
                return component

    def _names(self, event: dict) -> tuple[str, ...]:
        resolved = self._resolve(_without_null(event), set())
        values = [resolved["const"]] if "const" in resolved else resolved.get("enum") or []
        return tuple(dict.fromkeys(value for value in values if isinstance(value, str)))

    def _resolve(self, schema: dict, visited: set[str]) -> dict:
        """
        A schema with everything that it gets from `$ref` and `allOf`.

        The names of the components that it uses are added to `visited`. One that is there already adds nothing.
        """
        parts = list(schema.get("allOf") or [])
        name = utils.schema_ref(schema.get("$ref", ""))
        if name and name not in visited:
            visited.add(name)
            parts.insert(0, self.components[name])
        resolved: dict = {}
        for part in parts:
            resolved = _merge(resolved, self._resolve(part, visited))
        return _merge(resolved, {key: value for key, value in schema.items() if key not in ("$ref", "allOf")})

    def _data(self, data: dict) -> tuple[dict | None, str | None]:
        """The `payload` and the `constant` of an event."""
        resolved = self._resolve(_without_null(data), set())
        if "contentSchema" in resolved:
            return resolved["contentSchema"], None
        if _is_json(resolved.get("contentMediaType")):
            return {}, None
        if not self._is_text(data, frozenset()):
            return data, None
        constant = resolved.get("const")
        return None, constant if isinstance(constant, str) else None

    def _is_text(self, schema: dict, seen: frozenset[str]) -> bool:
        """True for a string. The standard says `data` is one, so a schema that doesn't say what it is counts too."""
        visited = set(seen)
        resolved = self._resolve(schema, visited)
        if "type" in resolved:
            return resolved["type"] == utils.DataType.STRING
        if members := _union_members(resolved):
            return all(self._is_text(member, frozenset(visited)) for member in members)
        values = [resolved["const"]] if "const" in resolved else resolved.get("enum") or []
        return all(isinstance(value, str) for value in values) and not any(
            resolved.get(keyword) for keyword in ("properties", "items", "additionalProperties")
        )


def _is_json(media_type: typing.Any) -> bool:
    if not isinstance(media_type, str):
        return False
    return _essence(media_type) == "application/json" or _essence(media_type).endswith("+json")


def _has_class(event: Envelope | EventUnion) -> bool:
    """True if the item is the event, and not only its data."""
    return isinstance(event, EventUnion) or bool(event.names)


class ItemTypes:
    """Gives the Python type of the items of a stream, and writes the classes that it needs to schemas.py."""

    def __init__(
        self,
        spec: cicerone_openapi_spec.OpenAPISpec,
        schemas_generator: schemas.SchemasGenerator,
        streams: list[StreamResponse],
    ) -> None:
        self.schemas_generator = schemas_generator
        components = cicerone_compat.component_schemas(spec)
        self.components = {name: read_schema(schema, components) for name, schema in components.items()}
        self.reader = EventReader(self.components)
        # What writes the classes that other classes refer to by name, until those are written
        self._postponed: list[typing.Callable[[], None]] = []
        self.has_event_classes = False
        for stream in streams:
            event = self.reader.read(stream.item_schema) if stream.media_type == EVENT_STREAM else None
            if event is None:
                continue
            for each in _events(event):
                schemas_generator.add_discriminator_tags(each.payload)
            if _has_class(event):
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

    def _event_type(self, schema: dict, name: str) -> str:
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
            return f'"{self._write_root_model(f"{name}EventData", {"allOf": [payload]}, root_type, nullable=False)}"'
        return item_type

    def _has_event(self, schema: dict, seen: frozenset[str]) -> bool:
        """True if the type of a schema is an `SSEEvent` class, or a union with one."""
        name = utils.schema_ref(schema.get("$ref", ""))
        if name in self.schemas_generator.component_writers:
            return True
        if name in seen:
            return False
        members = (
            [self.components[name]]
            if name
            else _union_members(_simplify(schema, use_limits=self.schemas_generator.use_limits)[0])
        )
        return any(self._has_event(member, seen | {name} if name else seen) for member in members)

    def _register(self, event: Envelope | EventUnion) -> None:
        """Tell the schemas generator which components are events, before it writes the components."""
        if event.component is not None:
            self.schemas_generator.add_discriminator_tags(self.components[event.component])
            class_name = utils.class_name_titled(event.component)
            self.schemas_generator.component_writers[event.component] = schemas.ComponentWriter(
                write=functools.partial(self._write_event, event, class_name, class_name),
                refers_to=_member_components(event),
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

    def _json_type(self, schema: dict, default_name: str) -> str:
        """
        The type of a JSON value, with the name of a class as a forward reference.

        The runtime validates only models and unions, so all other types get a `RootModel`.
        """
        use_limits = self.schemas_generator.use_limits
        value, nullable = _simplify(schema, use_limits=use_limits)
        target = self._follow(value)
        if target is None or schemas.value_type(target, use_limits=use_limits) == "typing.Any":
            return "typing.Any"

        title = value.get("title")
        name = (utils.class_name_titled(title) if title else "") or default_name
        if ref := value.get("$ref"):
            component = utils.class_name_titled(utils.schema_ref(ref))
            if target.get("enum") or schemas.value_type(target, use_limits=use_limits):
                class_name = self._write_root_model(default_name, schema, component, nullable)
                return f'"{class_name}"'
            class_name = component
        elif value.get("type") == "array" or any(value.get(keyword) for keyword in (*_COMBINATIONS, "properties")):
            class_name, is_new = self._claim(name, schema)
            if is_new:
                self._postponed.append(
                    functools.partial(self.schemas_generator.write_schema, class_name, value, inline=True)
                )
        else:
            plain_type = schemas.value_type(value, use_limits=use_limits) or utils.get_type(
                value, use_limits=use_limits
            )
            class_name = self._write_root_model(name, schema, plain_type, nullable)
            return f'"{class_name}"'
        return utils.union_for_py_ver([f'"{class_name}"', "None"]) if nullable else f'"{class_name}"'

    def _follow(self, schema: dict) -> dict | None:
        """The schema that a `$ref` leads to, or None if it leads to itself."""
        seen = set()
        while ref := schema.get("$ref"):
            name = utils.schema_ref(ref)
            if name in seen:
                return None
            seen.add(name)
            schema, _ = _simplify(self.components[name], use_limits=self.schemas_generator.use_limits)
        return schema

    def _write_root_model(self, name: str, schema: dict, root_type: str, nullable: bool) -> str:
        if nullable:
            root_type = utils.union_for_py_ver([utils.strip_none_from_type(root_type), "None"])
        class_name, is_new = self._claim(name, schema)
        if is_new:
            self._postponed.append(functools.partial(self.schemas_generator.write_root_model, class_name, root_type))
        return class_name

    def _claim(self, name: str, schema: dict) -> tuple[str, bool]:
        """
        The name for the class of a schema, and True if nothing has that name yet.

        The class of an equal schema is used again. A name that another schema has gets a number.
        """
        generator = self.schemas_generator
        class_name, number = name, 2
        while class_name in generator.sources or class_name in generator.schemas:
            source = read_schema(generator.sources.get(class_name), self.components)
            if source == schema and class_name not in generator.plain_types:
                return class_name, False
            class_name, number = f"{name}_{number}", number + 1
        generator.sources[class_name] = schema
        return class_name, True
