import functools
import json
import keyword
import os
import pathlib
import re
import typing
from urllib import parse

import pydantic
from cicerone.spec import openapi_spec as cicerone_openapi_spec
from rich import markup

from clientele import settings
from clientele.generators import cicerone_compat
from clientele.generators.shared import limits

# Soft keywords are pinned rather than read from keyword.softkwlist, which differs by
# interpreter ("type" from 3.12, "lazy" from 3.15): generated names must not depend on
# the Python running the CLI. These are 3.12's, which generated clients already use.
_SOFT_KEYWORDS = ("_", "case", "match", "type")
RESERVED_WORDS = frozenset(list(keyword.kwlist) + list(_SOFT_KEYWORDS))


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
# The names that client.py imports only with `--limits`. Without it, a function can have them, as in earlier versions.
LIMITS_RESERVED_FUNCTION_NAMES = frozenset(["pydantic"])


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
    "binary": "bytes",
}


class DataType:
    INTEGER = "integer"
    NUMBER = "number"
    STRING = "string"
    BOOLEAN = "boolean"
    ARRAY = "array"
    OBJECT = "object"
    NULL = "null"
    ONE_OF = "oneOf"
    ANY_OF = "anyOf"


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


def discriminated_components(members: list[dict]) -> list[str]:
    """
    The components in a union that pydantic can select by a discriminator.

    It needs at least two members, and each one must be a model. If not, the list is empty.
    """
    refs = {member.get("$ref") for member in members}
    if None in refs or len(refs) < 2:
        return []
    return [schema_ref(member["$ref"]) for member in members]


def discriminated_union(union_type: str, members: list[dict], property_name: str) -> str:
    """
    Annotate a union with its discriminator.

    Without one that pydantic can use, return the union as it is: pydantic picks the member
    that fits best.
    """
    if not discriminated_components(members):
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


def get_func_name(operation: dict, path: str, *, use_limits: bool) -> str:
    if operation.get("operationId"):
        name = _snake_case(operation["operationId"].split("__")[0])
    else:
        name = _snake_case(path)
    # Anything else that can't be in a Python name, such as the ":" of "jobs:list"
    name = re.sub(r"\W", "_", name) or "root"
    if name[0].isdigit():
        name = f"_{name}"
    reserved = RESERVED_FUNCTION_NAMES | LIMITS_RESERVED_FUNCTION_NAMES if use_limits else RESERVED_FUNCTION_NAMES
    return f"{name}_" if name in reserved else name


def get_type(t, *, use_limits: bool):
    """
    The Python type of a schema, as source code.

    With `use_limits`, it has the limits of the schema, such as `maxLength`.
    """
    if "const" in t:
        return f"typing.Literal[{repr(t['const'])}]"

    # An inline enum (e.g. a property) becomes a Literal, like `const`, so it can be a
    # discriminator. Top-level enum components are generated as enum.Enum classes elsewhere.
    if (enum_values := t.get("enum")) and "$ref" not in t:
        literal_values = [v for v in enum_values if v is not None]
        if literal_values and all(isinstance(v, (str, int)) for v in literal_values):
            literal = f"typing.Literal[{', '.join(repr(v) for v in literal_values)}]"
            if t.get("nullable", False) or None in enum_values:
                return f"typing.Optional[{literal}]"
            return literal

    t_type = t.get("type")
    t_format = t.get("format")
    t_nullable = t.get("nullable", False)

    # Handle oneOf - creates a union type (with optional discriminator support)
    if one_of := t.get("oneOf"):
        union_types = [get_type(schema, use_limits=use_limits) for schema in one_of]
        result = union_for_py_ver(union_types)

        # Check for discriminator and wrap with Annotated if present
        if discriminator := t.get("discriminator"):
            if property_name := discriminator.get("propertyName"):
                result = discriminated_union(result, one_of, property_name)

        # Apply nullable wrapper if needed
        if t_nullable:
            return f"typing.Optional[{result}]"
        return result

    # Handle anyOf - creates a union type (no discriminator support per OpenAPI spec)
    if any_of := t.get("anyOf"):
        union_types = [get_type(schema, use_limits=use_limits) for schema in any_of]
        result = union_for_py_ver(union_types)
        # Apply nullable wrapper if needed
        if t_nullable:
            return f"typing.Optional[{result}]"
        return result

    # Handle regular types
    base_type = None
    if t_type == DataType.STRING:
        base_type = STRING_FORMAT_TYPES.get(t_format, "str") if isinstance(t_format, str) else "str"
    elif t_type == DataType.INTEGER:
        base_type = "int"
    elif t_type == DataType.NUMBER:
        # Check formatting for a decimal type
        if t_format == "decimal":
            base_type = "decimal.Decimal"
        else:
            base_type = "float"
    elif t_type == DataType.BOOLEAN:
        base_type = "bool"
    elif t_type == DataType.OBJECT:
        base_type = "dict[str, typing.Any]"
    elif t_type == DataType.NULL:
        # OpenAPI 3.1.0 uses {"type": "null"} for null values
        # In Python, this should be None
        base_type = "None"
    elif t_type == DataType.ARRAY:
        inner_class = get_type(t.get("items"), use_limits=use_limits) if t.get("items") else "typing.Any"
        base_type = f"list[{inner_class}]"
    elif ref := t.get("$ref"):
        # Handle component-based references
        if "#/components/schemas/" in ref:
            # Use forward reference (quoted string) for Pydantic model properties
            # This allows classes to reference other classes that may be defined later
            base_type = f'"{class_name_titled(ref.replace("#/components/schemas/", ""))}"'
        else:
            # Path-based references are not supported - use typing.Any
            # These are inline schemas in the OpenAPI spec
            base_type = "typing.Any"
    elif t_type is None:
        # In this case, make it an "Any"
        base_type = "typing.Any"
    else:
        # Not a JSON schema type. Never write it to the client: it would be run as Python code.
        base_type = "typing.Any"

    if use_limits:
        base_type = limits.with_limits(base_type, t)

    # Apply nullable wrapper if the type is nullable
    if base_type and t_nullable:
        return f"typing.Optional[{base_type}]"

    return base_type if base_type else "typing.Any"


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


@functools.lru_cache(maxsize=128)
def schema_ref(ref: str) -> str:
    return ref.replace("#/components/schemas/", "")


@functools.lru_cache(maxsize=128)
def param_ref(ref: str) -> str:
    return ref.replace("#/components/parameters/", "")


def get_param_from_ref(spec: cicerone_openapi_spec.OpenAPISpec, param: dict) -> dict:
    """Get parameter from reference and convert to dict using centralized compat layer."""
    ref = param.get("$ref", "")
    stripped_name = param_ref(ref)
    param_obj = spec.components.parameters.get(stripped_name)
    if param_obj is None:
        return {}
    return cicerone_compat.parameter_to_dict(param_obj)


def _resolve_component(components: dict, prefix: str, ref: str) -> typing.Any:
    """Look up a component, and follow it if it's a reference to another one."""
    seen: set[str] = set()
    while ref and ref not in seen:
        seen.add(ref)
        component = components.get(ref.replace(prefix, ""))
        ref = cicerone_compat.get_pydantic_extra(component, "$ref")
        if not ref:
            return component
    return None


def get_response_from_ref(spec: cicerone_openapi_spec.OpenAPISpec, ref: str) -> dict:
    """Get a `#/components/responses/...` response and convert to dict using centralized compat layer."""
    response_obj = _resolve_component(spec.components.responses, "#/components/responses/", ref)
    if response_obj is None:
        return {}
    return cicerone_compat.response_to_dict(response_obj)


def get_request_body_from_ref(spec: cicerone_openapi_spec.OpenAPISpec, ref: str) -> dict:
    """Get a `#/components/requestBodies/...` request body and convert to dict using centralized compat layer."""
    request_body_obj = _resolve_component(spec.components.request_bodies, "#/components/requestBodies/", ref)
    if request_body_obj is None:
        return {}
    return cicerone_compat.request_body_to_dict(request_body_obj)


def get_schema_from_ref(spec: cicerone_openapi_spec.OpenAPISpec, ref: str) -> dict:
    """Get schema from reference and convert to dict using centralized compat layer."""
    stripped_name = schema_ref(ref)
    schema_obj = spec.components.schemas.get(stripped_name)
    if schema_obj is None:
        return {}
    return cicerone_compat.schema_to_dict(schema_obj)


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
    return re.sub(r'"([A-Za-z_][A-Za-z0-9_]*)"', r"\1", type_string)


def resolve_forward_refs_for_client(type_string: str) -> str:
    """Replace forward references with schemas module references for client.py context."""
    return re.sub(r'"([A-Za-z_][A-Za-z0-9_]*)"', r"schemas.\1", type_string)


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
