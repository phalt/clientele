"""
A small, independent reading of an OpenAPI document.

The end-to-end tests compare a generated client with the document it came from, so this module
must not reuse the generator's own parsing: a shared bug would hide itself.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
import re
import typing
from urllib import parse

import yaml

# The methods clientele generates functions for
METHODS = ("get", "post", "put", "patch", "delete")

# The streams that clientele generates functions for. If a response has several, the first one here is used.
STREAMS = ("text/event-stream", "application/jsonl", "application/x-ndjson")

# Optional properties are left out below this depth, so recursive schemas end
MAX_DEPTH = 4

# One canonical value for each string format: it must survive a parse and a dump unchanged
STRING_SAMPLES = {
    "uuid": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "date-time": "2026-01-02T03:04:05Z",
    "date": "2026-01-02",
    "time": "03:04:05",
    "duration": "P1D",
}


@dataclasses.dataclass(frozen=True)
class Operation:
    method: str
    path: str
    definition: dict[str, typing.Any]
    parameters: list[dict[str, typing.Any]]

    @property
    def label(self) -> str:
        return f"{self.method.upper()} {self.path}"

    def parameters_in(self, location: str) -> list[dict[str, typing.Any]]:
        return [p for p in self.parameters if p["in"] == location]

    @property
    def path_pattern(self) -> re.Pattern[str]:
        parts = re.split(r"\{[^}]+\}", self.path)
        return re.compile("[^/]+".join(re.escape(part) for part in parts))


class Document:
    def __init__(self, raw: dict[str, typing.Any]) -> None:
        self.raw = raw
        self.operations = list(self._operations())

    @classmethod
    def load(cls, path: pathlib.Path) -> Document:
        text = path.read_text(encoding="utf-8")
        return cls(json.loads(text) if path.suffix == ".json" else yaml.safe_load(text))

    def _operations(self) -> typing.Iterator[Operation]:
        for path, item in self.raw.get("paths", {}).items():
            shared = [self.resolve(p) for p in item.get("parameters", [])]
            for method in METHODS:
                if method in item:
                    own = [self.resolve(p) for p in item[method].get("parameters", [])]
                    # An operation's parameter replaces the path item's with the same name and location
                    merged = {(p["name"], p["in"]): p for p in shared + own}
                    yield Operation(method, path, item[method], list(merged.values()))

    def resolve(self, node: dict[str, typing.Any]) -> dict[str, typing.Any]:
        while "$ref" in node:
            node = self._target(node["$ref"])
        return node

    def _target(self, ref: str) -> dict[str, typing.Any]:
        target: typing.Any = self.raw
        for part in parse.unquote(ref).removeprefix("#/").split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        return target

    def find_operation(self, method: str, url_path: str) -> Operation | None:
        matches = [op for op in self.operations if op.method == method.lower() and op.path_pattern.fullmatch(url_path)]
        # `/users/me` wins over `/users/{id}`
        return min(matches, key=lambda op: op.path.count("{"), default=None)

    def json_schema(self, content_holder: dict[str, typing.Any]) -> dict[str, typing.Any] | None:
        """The JSON schema of a request body or response, or None if it has no JSON content."""
        for media_type, media in self.resolve(content_holder).get("content", {}).items():
            if "json" in media_type and "schema" in media:
                return media["schema"]
        return None

    def request_body(self, operation: Operation) -> tuple[str, dict[str, typing.Any]] | None:
        """The media type and schema of the body to send: JSON if the operation accepts it, or else the first one."""
        content = self.resolve(operation.definition.get("requestBody", {})).get("content", {})
        media_type = next((m for m in content if "json" in m or "*" in m), next(iter(content), None))
        return None if media_type is None else (media_type, content[media_type].get("schema", {}))

    def success_response(self, operation: Operation) -> tuple[int, dict[str, typing.Any]] | None:
        """The status and definition of the lowest 2xx response, if the operation documents one."""
        responses = {str(code): response for code, response in operation.definition.get("responses", {}).items()}
        for code in sorted(responses):
            if code.startswith("2"):
                return (200 if code.upper() == "2XX" else int(code)), self.resolve(responses[code])
        return None

    def stream(self, operation: Operation) -> tuple[str, dict[str, typing.Any]] | None:
        """The media type and media type object of the stream that an operation answers with, if it has one."""
        success = self.success_response(operation)
        content = success[1].get("content", {}) if success else {}
        return next(((m, content[m]) for m in STREAMS if "itemSchema" in content.get(m, {})), None)

    def has_other_content(self, operation: Operation) -> bool:
        success = self.success_response(operation)
        return success is not None and any(m not in STREAMS for m in success[1].get("content", {}))

    def stream_items(self, schema: dict[str, typing.Any]) -> list[dict[str, typing.Any]]:
        """The schema of each kind of item: the members of a union, at any depth, or the schema itself."""
        base = {key: value for key, value in schema.items() if key not in ("oneOf", "anyOf", "discriminator")}
        members = schema.get("oneOf") or schema.get("anyOf") or []
        if "$ref" in base and not members:
            return self.stream_items(self._target(base["$ref"]))
        if not members:
            return [self._merge_all_of(schema) if "allOf" in schema else schema]
        return [
            self._merge_all_of({"allOf": [member, base]}) if base else member
            for each in members
            for member in self.stream_items(each)
        ]

    def sample_event(self, schema: dict[str, typing.Any], *, optional: bool) -> tuple[dict[str, str], typing.Any]:
        """The fields of a server-sent event as text, and the value of its data."""
        properties = schema["properties"]
        data = self.resolve(properties.get("data", {}))
        fields = {}
        if "event" in properties:
            fields["event"] = self.sample(properties["event"])
        if "contentSchema" in data:
            value = self.sample(data["contentSchema"], optional=optional)
            return {**fields, "data": json.dumps(value)}, value
        value = data.get("const", "text" if data else "")
        return {**fields, "data": value}, value

    def sample(self, schema: dict[str, typing.Any] | bool, *, optional: bool = True, depth: int = 0) -> typing.Any:
        """
        Build a value that the schema accepts. `optional` includes the properties that aren't required.
        """
        if isinstance(schema, bool):
            return "anything"
        schema = self.resolve(schema)
        nested: typing.Any = lambda s: self.sample(s, optional=optional, depth=depth + 1)  # noqa: E731

        if "const" in schema:
            return schema["const"]
        if "enum" in schema:
            return next(value for value in schema["enum"] if value is not None)
        if "allOf" in schema:
            return self.sample(self._merge_all_of(schema), optional=optional, depth=depth)
        for keyword in ("oneOf", "anyOf"):
            if keyword in schema:
                return self._sample_union(schema, schema[keyword], optional=optional, depth=depth)

        types = schema.get("type")
        type_ = next((t for t in types if t != "null"), "null") if isinstance(types, list) else types
        if type_ is None and ("properties" in schema or "additionalProperties" in schema):
            type_ = "object"

        if type_ == "string":
            return STRING_SAMPLES.get(schema.get("format", "")) or _sample_text(schema)
        if type_ in ("integer", "number"):
            return _sample_number(schema, 7 if type_ == "integer" else 1.5)
        if type_ == "boolean":
            return True
        if type_ == "null":
            return None
        if type_ == "array":
            items = schema.get("items", {})
            count = max(schema.get("minItems", 0), 0 if depth > MAX_DEPTH else 1)
            return [nested(items) for _ in range(count)]
        if type_ == "object":
            return self._sample_object(schema, optional=optional, depth=depth)
        return "anything"

    def _sample_object(self, schema: dict[str, typing.Any], *, optional: bool, depth: int) -> dict[str, typing.Any]:
        required = schema.get("required", [])
        include_optional = optional and depth <= MAX_DEPTH
        value = {
            name: self.sample(definition, optional=optional, depth=depth + 1)
            for name, definition in schema.get("properties", {}).items()
            if name in required or include_optional
        }
        if isinstance(schema.get("additionalProperties"), dict) and include_optional:
            value["extra_key"] = self.sample(schema["additionalProperties"], optional=optional, depth=depth + 1)
        return value

    def _merge_all_of(self, schema: dict[str, typing.Any]) -> dict[str, typing.Any]:
        merged = {key: value for key, value in schema.items() if key != "allOf"}
        for part in schema["allOf"]:
            part = self.resolve(part)
            part = self._merge_all_of(part) if "allOf" in part else part
            merged = {
                **part,
                **merged,
                "properties": {**part.get("properties", {}), **merged.get("properties", {})},
                "required": [*part.get("required", []), *merged.get("required", [])],
            }
        return merged

    def _sample_union(
        self, schema: dict[str, typing.Any], members: list[dict[str, typing.Any]], *, optional: bool, depth: int
    ) -> typing.Any:
        member = next((m for m in members if self.resolve(m).get("type") != "null"), members[0])
        value = self.sample(member, optional=optional, depth=depth)
        discriminator = schema.get("discriminator")
        if discriminator and isinstance(value, dict):
            name = discriminator["propertyName"]
            definition = self.resolve(self.resolve(member).get("properties", {}).get(name, {}))
            if "const" not in definition and "enum" not in definition:
                ref = member.get("$ref", "")
                by_ref = {target: tag for tag, target in discriminator.get("mapping", {}).items()}
                value[name] = by_ref.get(ref) or by_ref.get(ref.rpartition("/")[2]) or ref.rpartition("/")[2]
        return value


def _sample_text(schema: dict[str, typing.Any]) -> str:
    pattern = schema.get("pattern")
    if pattern is None:
        return "text".ljust(schema.get("minLength", 0), "x")[: schema.get("maxLength")]
    if re.search(pattern, "text"):
        return "text"
    # Enough for the patterns in the documents: the first one of `(a|b)`, and hexadecimal digits
    text = re.sub(r"\((\w+)(?:\|\w+)*\)", r"\1", pattern.removeprefix("^").removesuffix("$"))
    text = re.sub(r"\[0-9a-fA-F\]\{(\d+)\}", lambda match: "a" * int(match[1]), text)
    assert re.search(pattern, text), f"no sample for the pattern {pattern}"
    return text


def _sample_number(schema: dict[str, typing.Any], preferred: float) -> float:
    return min(max(preferred, schema.get("minimum", preferred)), schema.get("maximum", preferred))
