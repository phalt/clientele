"""
Find the streams in an OpenAPI document, and choose the type of their items.

A media type object describes a stream with `itemSchema`, which is the schema of one item.
"""

import dataclasses
import typing

from cicerone.spec import openapi_spec as cicerone_openapi_spec
from rich import console as rich_console

from clientele.generators import cicerone_compat
from clientele.generators.shared import schemas, utils

console = rich_console.Console()

# The media types that the runtime can read, with the `streaming_response` argument for each.
# If a response has several of them, the first one here is used.
STREAM_MEDIA_TYPES = {
    "application/jsonl": "True",
    "application/x-ndjson": "True",
    "application/ndjson": "True",
    "application/x-jsonlines": "True",
}

_COMBINATIONS = ("allOf", "oneOf", "anyOf")
_KEYWORD_TYPES = {
    "$ref": str,
    "title": str,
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

    @property
    def streaming_response(self) -> str:
        """The Python source of the decorator argument."""
        return STREAM_MEDIA_TYPES[self.media_type]


@dataclasses.dataclass(frozen=True)
class Responses:
    """The responses of an operation, divided between the functions that read them."""

    stream: StreamResponse | None
    # For the function that reads the full body, or None if the operation doesn't need one
    others: dict | None
    # Each stream that no function reads
    unread: list[str]


def read_responses(spec: cicerone_openapi_spec.OpenAPISpec, responses: dict) -> Responses:
    """
    Select the stream of an operation from its responses.

    The first success response with a stream is used, and in it the first media type of `STREAM_MEDIA_TYPES`.
    """
    contents = {code: _content(spec, response) for code, response in responses.items()}
    success = [code for code in responses if code.startswith("2")]
    success = success or [code for code in responses if code.upper() == "DEFAULT"]
    streams = [
        (code, media_type)
        for code, content in contents.items()
        for media_type, details in content.items()
        if isinstance(details, dict) and "itemSchema" in details
    ]
    readable = [(code, name) for code, name in streams if code in success and _essence(name) in STREAM_MEDIA_TYPES]
    has_other_content = any(_essence(name) not in STREAM_MEDIA_TYPES for code in success for name in contents[code])
    if not readable or has_other_content:
        return Responses(None, responses, [_describe(*each) for each in streams])

    preference = list(STREAM_MEDIA_TYPES)
    code = readable[0][0]
    media_type = min((name for c, name in readable if c == code), key=lambda name: preference.index(_essence(name)))
    return Responses(
        stream=StreamResponse(_essence(media_type), read_schema(contents[code][media_type]["itemSchema"])),
        others=None,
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


def read_schema(node: typing.Any) -> dict:
    """
    A schema in which every schema is a dict, because the rest of the generator needs that.

    From OpenAPI 3.1, `true` is a schema too, and means the same as `{}`. A keyword with a value
    that the standard doesn't allow is left out.
    """
    if not isinstance(node, dict):
        return {}
    schema = {
        keyword: value for keyword, value in node.items() if isinstance(value, _KEYWORD_TYPES.get(keyword, object))
    }
    for keyword in _COMBINATIONS:
        if keyword in schema:
            schema[keyword] = [read_schema(member) for member in schema[keyword]]
    for keyword in ("items", "contentSchema"):
        if keyword in schema:
            schema[keyword] = read_schema(schema[keyword])
    if "properties" in schema:
        schema["properties"] = {name: read_schema(value) for name, value in schema["properties"].items()}
    if isinstance(schema.get("additionalProperties"), dict):
        schema["additionalProperties"] = read_schema(schema["additionalProperties"])
    return schema


def _simplify(schema: dict) -> tuple[dict, bool]:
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
            and len({utils.get_type(member) for member in members}) == 1
        ):
            return schema, nullable
        schema = members[0]


class ItemTypes:
    """Gives the Python type of the items of a stream, and writes the classes that it needs to schemas.py."""

    def __init__(self, spec: cicerone_openapi_spec.OpenAPISpec, schemas_generator: schemas.SchemasGenerator) -> None:
        self.schemas_generator = schemas_generator
        self.components = {
            name: read_schema(schema) for name, schema in cicerone_compat.component_schemas(spec).items()
        }

    def item_type(self, stream: StreamResponse, func_name: str) -> str:
        """The type of an item, as client.py names it."""
        item_type = self._json_type(stream.item_schema, f"{utils.class_name_titled(func_name)}Item")
        return utils.resolve_forward_refs_for_client(item_type)

    def _json_type(self, schema: dict, default_name: str) -> str:
        """
        The type of a JSON value, with the name of a class as a forward reference.

        The runtime validates only models and unions, so all other types get a `RootModel`.
        """
        value, nullable = _simplify(schema)
        target = self._follow(value)
        if target is None or schemas.value_type(target) == "typing.Any":
            return "typing.Any"

        title = value.get("title")
        name = (utils.class_name_titled(title) if title else "") or default_name
        if ref := value.get("$ref"):
            component = utils.class_name_titled(utils.schema_ref(ref))
            if target.get("enum") or schemas.value_type(target):
                class_name = self._write_root_model(default_name, schema, component, nullable)
                return f'"{class_name}"'
            class_name = component
        elif value.get("type") == "array" or any(value.get(keyword) for keyword in (*_COMBINATIONS, "properties")):
            class_name, is_new = self._claim(name, schema)
            if is_new:
                self.schemas_generator.write_schema(class_name, value, inline=True)
        else:
            plain_type = schemas.value_type(value) or utils.get_type(value)
            class_name = self._write_root_model(name, schema, plain_type, nullable)
            return f'"{class_name}"'
        return utils.union_for_py_ver([f'"{class_name}"', "None"]) if nullable else f'"{class_name}"'

    def _follow(self, schema: dict) -> dict | None:
        """The schema that a `$ref` leads to, or None if the document doesn't have it."""
        seen = set()
        while ref := schema.get("$ref"):
            name = utils.schema_ref(ref)
            if name in seen or name not in self.components:
                console.log(f"[yellow]Warning: Schema {utils.terminal_text(ref)} not found, using typing.Any")
                return None
            seen.add(name)
            schema, _ = _simplify(self.components[name])
        return schema

    def _write_root_model(self, name: str, schema: dict, root_type: str, nullable: bool) -> str:
        if nullable:
            root_type = utils.union_for_py_ver([utils.strip_none_from_type(root_type), "None"])
        class_name, is_new = self._claim(name, schema)
        if is_new:
            self.schemas_generator.write_root_model(class_name, root_type)
        return class_name

    def _claim(self, name: str, schema: dict) -> tuple[str, bool]:
        """
        The name for the class of a schema, and True if nothing has that name yet.

        The class of an equal schema is used again. A name that another schema has gets a number.
        """
        generator = self.schemas_generator
        class_name, number = name, 2
        while class_name in generator.sources or class_name in generator.schemas:
            if class_name not in generator.plain_types and read_schema(generator.sources.get(class_name)) == schema:
                return class_name, False
            class_name, number = f"{name}_{number}", number + 1
        generator.sources[class_name] = schema
        return class_name, True
