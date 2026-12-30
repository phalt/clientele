import functools
import json
import keyword
import os
import pathlib
import re
import typing
from urllib import parse

import cicerone
import pydantic
from rich import markup

from clientele import settings

# Soft keywords are pinned rather than read from keyword.softkwlist, which differs by
# interpreter ("type" from 3.12, "lazy" from 3.15): generated names must not depend on
# the Python running the CLI. These are 3.12's, which generated clients already use.
_SOFT_KEYWORDS = ("_", "case", "match", "type")
RESERVED_WORDS = frozenset(list(keyword.kwlist) + list(_SOFT_KEYWORDS))


AnySchema = cicerone.Schema | bool
Node = typing.TypeVar("Node", bound=cicerone.Node)


def default_env_prefix(output_dir: str) -> str:
    """
    The environment variable prefix for a generated client's `Config`: the output
    directory's name, upper-cased, with anything that isn't a letter or digit turned
    into `_`, e.g. `path/to/billing-client/` -> `BILLING_CLIENT_`.
    """
    name = re.sub(r"[^A-Za-z0-9]+", "_", pathlib.Path(output_dir).resolve().name).strip("_").upper()
    return f"{name}_" if name else ""


# Names that generated modules already use. A component, or an operation, with one of
# these names would replace the import or the client that the rest of the module needs.
RESERVED_CLASS_NAMES = frozenset([*keyword.kwlist, "DecimalNumber", "ListResponse"])
RESERVED_FUNCTION_NAMES = frozenset(
    [*keyword.kwlist, "client", "clientele_api", "datetime", "decimal", "schemas", "typing", "uuid"]
)


def string_literal(value: str) -> str:
    """Python source for a string, in double quotes, with anything special escaped."""
    return json.dumps(value, ensure_ascii=False)


def one_line(text: str) -> str:
    """Text from a document as one line, without control characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def terminal_text(text: str) -> str:
    """Text from a document to print. It can't move the cursor, or add colours and links."""
    return markup.escape(one_line(text))


def url_without_secrets(url: str) -> str:
    """The URL of a document to write to MANIFEST.md, which is usually committed."""
    parts = parse.urlsplit(url)
    fields = [field.partition("=") for field in parts.query.split("&")]
    query = "&".join(
        name + equals + ("REDACTED" if equals and re.search(r"(?i)auth|key|passw|secret|sig|token", name) else value)
        for name, equals, value in fields
    )
    return parts._replace(netloc=parts.netloc.rpartition("@")[2], query=query).geturl()


def docstring_text(text: str) -> str:
    """Escape text so that it can't end, or put an invalid escape in, a triple-quoted docstring."""
    return text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')


def unique_name(name: str, taken: typing.Container[str]) -> str:
    """Return `name`, or `name_2`, `name_3`, ... if it's taken."""
    candidate, suffix = name, 2
    while candidate in taken:
        candidate, suffix = f"{name}_{suffix}", suffix + 1
    return candidate


def get_client_project_directory_path(output_dir: str) -> str:
    """
    Returns a dot-notation path for the client directory, for absolute imports.
    Assumes that the `clientele` command is being run in the
    project root directory, and that a trailing slash marks a package path.

    Returns an empty string when relative imports must be used instead: for an output
    directory without a trailing slash, an absolute path, or a path that isn't a valid
    dotted module name (such as `./out/` or `my-client/`).
    """
    if os.path.isabs(output_dir) or not output_dir.endswith(os.sep):
        return ""

    parts = [p for p in output_dir.split(os.sep) if p]
    if not all(part.isidentifier() and not keyword.iskeyword(part) for part in parts):
        return ""
    return ".".join(parts)


# String `format`s that map to a Python type pydantic parses from the JSON string.
# Any other format (including `uri`, `email`, ...) stays `str`.
STRING_FORMAT_TYPES = {
    "uuid": "uuid.UUID",
    "date-time": "datetime.datetime",
    "date": "datetime.date",
    "time": "datetime.time",
    "duration": "datetime.timedelta",
}


class DataType:
    INTEGER = "integer"
    NUMBER = "number"
    STRING = "string"
    BOOLEAN = "boolean"
    ARRAY = "array"
    OBJECT = "object"
    NULL = "null"


@functools.lru_cache(maxsize=256)
def class_name_titled(input_str: str) -> str:
    """
    Make the input string suitable for a class name
    """
    # Capitalize the first letter always
    input_str = input_str[:1].title() + input_str[1:]
    # Remove any bad characters with an empty space in a single pass
    trans_table = str.maketrans(".-_></{}", "        ")
    input_str = input_str.translate(trans_table)
    if " " in input_str:
        # Capitalize all the spaces
        input_str = input_str.title()
    # Remove all the spaces, and anything else that can't be in a Python name
    name = "".join(c for c in input_str if f"_{c}".isidentifier())
    if name[:1].isdigit():
        name = f"_{name}"
    return f"{name}_" if name in RESERVED_CLASS_NAMES else name


@functools.lru_cache(maxsize=256)
def snake_case_prop(input_str: str) -> str:
    """
    Clean a property to not have invalid characters.
    Returns a "snake_case" version of the input string
    """
    # Sanitize: replace special chars and keep only valid Python identifier characters
    trans_table = str.maketrans({">": "", "<": "", "-": "_", ".": "_", "/": "_", " ": "_"})
    result = input_str.translate(trans_table)
    result = "".join(c for c in result if f"_{c}".isidentifier())

    # Handle empty or digit-starting identifiers
    if not result:
        return "EMPTY"

    # Track if we need to prepend underscore for digit-starting identifier
    prepend_underscore = result[0].isdigit()
    if prepend_underscore:
        result = f"_{result}"

    # Avoid Python reserved words
    if result.lower() in RESERVED_WORDS:
        result = result + "_"

    # Convert to snake_case unless already uppercase or no letters
    has_letters = any(c.isalpha() for c in result)
    if has_letters and not result.isupper():
        result = "".join(["_" + i.lower() if i.isupper() else i for i in result])
        # Only strip leading underscores if we didn't intentionally add one for digit-starting identifier
        if not prepend_underscore:
            result = result.lstrip("_")
            if result[:1].isdigit():
                result = f"_{result}"

    return result


@functools.lru_cache(maxsize=256)
def model_field_name(property_name: str) -> str:
    """
    The pydantic field name for an API property.

    This is `snake_case_prop`, except for names that pydantic doesn't accept as a field:
    a leading underscore (e.g. from "2fa"), or one of its own `model_...` attributes.
    """
    name = snake_case_prop(property_name)
    if name.startswith("_"):
        return f"field{name}"
    if name.startswith("model_") and hasattr(pydantic.BaseModel, name):
        return f"{name}_"
    return name


def follow(node: Node, spec: cicerone.OpenAPI) -> Node:
    """The object that a reference points to. A reference with no target gives the reference itself."""
    try:
        return spec.deref(node)
    except cicerone.RefError:
        return node


def component_class(ref: str | None, spec: cicerone.OpenAPI) -> str | None:
    """The class name for a reference to a schema component, or None if it points to anything else, or to nothing."""
    component = spec.component_name(ref) if ref else None
    if component is None or component[0] != "schemas" or component[1] not in spec.components.schemas:
        return None
    return class_name_titled(component[1])


def usable_schema(schema: AnySchema | None, spec: cicerone.OpenAPI) -> cicerone.Schema:
    """
    A schema to generate code from: one with keywords of its own, or a reference to a component.

    A component has a name, so a reference to it stays. A reference to anything else, such as a
    property of another schema, gives its target. `true`, and what has no schema, permit any value.
    """
    if isinstance(schema, cicerone.Schema) and schema.ref and not component_class(schema.ref, spec):
        target = follow(schema, spec)
        # A reference with no target gives itself
        schema = None if target is schema else target
    return schema if isinstance(schema, cicerone.Schema) else cicerone.Schema()


def union_members(schema: cicerone.Schema) -> list[AnySchema]:
    """The members of `anyOf`, or one for each type in `type: [string, integer]`."""
    types = [each for each in schema.types if each != DataType.NULL]
    if len(types) < 2:
        return schema.any_of
    # `format` and these other keywords apply to each type
    shared = {k: v for k, v in schema.to_dict().items() if k in ("format", "items", "properties", "required")}
    return [cicerone.Schema.model_validate({**shared, "type": each}) for each in types]


def single_type(schema: cicerone.Schema) -> str | None:
    """The type of a schema, without the `null` in `type: [string, "null"]`."""
    types = [each for each in schema.types if each != DataType.NULL]
    return types[0] if types else next(iter(schema.types), None)


def is_optional(schema: cicerone.Schema) -> bool:
    """True if null is permitted next to the type. A null member of `anyOf` or `oneOf` is in the union instead."""
    return schema.nullable or (DataType.NULL in schema.types and schema.types != [DataType.NULL])


def has_usable_default(schema: cicerone.Schema) -> bool:
    """True if there is a default that fits the type. In YAML, `default: no` is the text "no", not false."""
    expected = {
        # 0 and 1 work as a boolean
        DataType.BOOLEAN: int,
        DataType.INTEGER: int,
        DataType.NUMBER: (int, float),
    }.get(single_type(schema) or "", object)
    if not schema.has_default or schema.ref:
        return False
    return schema.default is None or len(schema.types) > 1 or isinstance(schema.default, expected)


def is_binary(schema: cicerone.Schema) -> bool:
    if schema.format == "binary":
        return True
    # How OpenAPI 3.1 describes a file
    return bool(
        single_type(schema) == DataType.STRING and schema.content_media_type and schema.content_encoding is None
    )


def discriminated_components(members: list[AnySchema], spec: cicerone.OpenAPI) -> list[str]:
    """
    The class names in a union that pydantic can select by a discriminator.

    It needs at least two members, and each one must be a model. If not, the list is empty.
    """
    names = [component_class(member.ref, spec) if isinstance(member, cicerone.Schema) else None for member in members]
    if len(set(names)) < 2:
        return []
    return [name for name in names if name] if all(names) else []


def discriminated_union(union_type: str, members: list[AnySchema], property_name: str, spec: cicerone.OpenAPI) -> str:
    """
    Annotate a union with its discriminator.

    Without one that pydantic can use, return the union as it is: pydantic picks the member
    that fits best.
    """
    if not discriminated_components(members, spec):
        return union_type
    return f'typing.Annotated[{union_type}, pydantic.Field(discriminator="{model_field_name(property_name)}")]'


def _split_upper(s):
    if not s:
        return ""
    res = re.findall(".[^A-Z]*", s)
    if len(res) > 1:
        return "_".join(res)
    return res[0]


def _snake_case(s):
    # Replace characters in a single pass
    trans_table = str.maketrans("/-.<>{} ", "________")
    s = s.translate(trans_table)
    s = _split_upper(s)
    return s[1:].lower() if s and s[0] == "_" else s.lower()


def get_func_name(operation: cicerone.Operation, path: str) -> str:
    if operation.operation_id:
        name = _snake_case(operation.operation_id.split("__")[0])
    else:
        name = _snake_case(path)
    # Anything else that can't be in a Python name, such as the ":" of "jobs:list"
    name = re.sub(r"\W", "_", name) or "root"
    if name[0].isdigit():
        name = f"_{name}"
    return f"{name}_" if name in RESERVED_FUNCTION_NAMES else name


def get_type(schema: AnySchema | None, spec: cicerone.OpenAPI, inside: frozenset[str] = frozenset()) -> str:
    """The Python type of a schema. A component is a quoted name, because its class can come later in the file."""
    if isinstance(schema, cicerone.Schema) and schema.ref:
        if name := component_class(schema.ref, spec):
            return f'typing.Optional["{name}"]' if spec.is_nullable(schema) else f'"{name}"'
        if schema.ref in inside:
            # A schema without a name that contains itself
            return "typing.Any"
        inside |= {schema.ref}
    schema = usable_schema(schema, spec)

    if schema.has_const and isinstance(schema.const, (str, int, type(None))):
        return f"typing.Literal[{schema.const!r}]"

    # An inline enum (e.g. a property) becomes a Literal, like `const`, so it can be a
    # discriminator. Top-level enum components are generated as enum.Enum classes elsewhere.
    if schema.enum:
        literal_values = [v for v in schema.enum if v is not None]
        if literal_values and all(isinstance(v, (str, int)) for v in literal_values):
            literal = f"typing.Literal[{', '.join(repr(v) for v in literal_values)}]"
            return f"typing.Optional[{literal}]" if is_optional(schema) or None in schema.enum else literal

    schema_type = single_type(schema)
    if schema.one_of:
        result = union_for_py_ver([get_type(member, spec, inside) for member in schema.one_of])
        if schema.discriminator:
            result = discriminated_union(result, schema.one_of, schema.discriminator.property_name, spec)
    elif members := union_members(schema):
        # No discriminator support per OpenAPI spec
        result = union_for_py_ver([get_type(member, spec, inside) for member in members])
    elif schema_type == DataType.STRING:
        result = "bytes" if is_binary(schema) else STRING_FORMAT_TYPES.get(schema.format or "", "str")
    elif schema_type == DataType.NUMBER:
        result = "decimal.Decimal" if schema.format == "decimal" else "float"
    elif schema_type == DataType.ARRAY:
        result = f"list[{get_type(schema.items, spec, inside)}]"
    else:
        # A type that isn't in JSON schema is never written to the client: it would be run as Python code
        result = {
            DataType.INTEGER: "int",
            DataType.BOOLEAN: "bool",
            DataType.OBJECT: "dict[str, typing.Any]",
            DataType.NULL: "None",
        }.get(schema_type or "", "typing.Any")
    return f"typing.Optional[{result}]" if is_optional(schema) else result


def replace_path_parameters(url: str, param_name_map: dict[str, str]) -> str:
    """
    Replace path parameters in a URL with their sanitized Python variable names.

    For example: "/factions/{factionSymbol}" becomes "/factions/{faction_symbol}"
    when param_name_map = {"faction_symbol": "factionSymbol"}

    Args:
        url: The URL path with parameters in {braces}
        param_name_map: Mapping from sanitized names to original API names

    Returns:
        URL with path parameters replaced with sanitized names
    """
    # Create reverse mapping: original -> sanitized
    reverse_map = {original: sanitized for sanitized, original in param_name_map.items()}

    def replace_param(match):
        param_name = match.group(1)
        # If we have a sanitized version, use it; otherwise keep original
        return "{" + reverse_map.get(param_name, param_name) + "}"

    # Find all {paramName} in URL and replace with {sanitized_name}
    return re.sub(r"\{([^}]+)\}", replace_param, url)


def union_for_py_ver(union_items: list) -> str:
    """
    Create a union type string based on Python version and content.
    Uses typing.Union if any items are forward references (quoted strings),
    otherwise uses modern | syntax for Python 3.10+
    """
    # Check if any items are forward references (quoted strings)
    has_forward_ref = any(isinstance(item, str) and item.startswith('"') for item in union_items)

    # Always use typing.Union for forward references or Python < 3.10
    minor = settings.PY_VERSION[1]
    if has_forward_ref or int(minor) < 10:
        return f"typing.Union[{', '.join(union_items)}]"
    else:
        return " | ".join(union_items)


def remove_forward_ref_quotes(type_string: str) -> str:
    """
    Remove quotes from forward references in a type string.

    Converts 'list["SomeType"]' to 'list[SomeType]'
    Converts 'dict[str, "SomeType"]' to 'dict[str, SomeType]'

    This is used for type aliases where forward references are not needed
    because all types are defined in the same module and model_rebuild() is called.
    """
    return re.sub(r'"([^\W\d]\w*)"', r"\1", type_string)


def resolve_forward_refs_for_client(type_string: str) -> str:
    """Replace forward references with schemas module references for client.py context."""
    return re.sub(r'"([^\W\d]\w*)"', r"schemas.\1", type_string)


def strip_none_from_type(type_string: str) -> str:
    """Strip None/Optional wrapping so the caller can re-wrap without duplication."""
    if type_string.startswith("typing.Optional[") and type_string.endswith("]"):
        return type_string[len("typing.Optional[") : -1]
    m = re.match(r"^typing\.Union\[(.+),\s*None\]$", type_string)
    if m:
        return m.group(1)
    if type_string.endswith(" | None"):
        return type_string[: -len(" | None")]
    return type_string
