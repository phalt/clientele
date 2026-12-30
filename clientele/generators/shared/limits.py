"""
The limits that a schema has for its values, such as `maxLength`, as arguments of `pydantic.Field`.

A document can't be trusted, and JSON schema allows more than pydantic does, e.g. a pattern with a
lookahead. So each limit is tried before it's written: one that pydantic doesn't accept would make
the whole client impossible to import.
"""

import decimal
import functools
import json
import typing

import pydantic
from rich import console as rich_console
from rich import markup

console = rich_console.Console()

_STRING_ARGUMENTS = {
    "minLength": "min_length",
    "maxLength": "max_length",
    "pattern": "pattern",
}
_NUMBER_ARGUMENTS = {
    "minimum": "ge",
    "maximum": "le",
    "exclusiveMinimum": "gt",
    "exclusiveMaximum": "lt",
    "multipleOf": "multiple_of",
}
_LIST_ARGUMENTS = {
    "minItems": "min_length",
    "maxItems": "max_length",
}

_ALLOWED_LIMIT_ARGUMENTS_BY_TYPE: dict[type, dict[str, str]] = {
    str: _STRING_ARGUMENTS,
    int: _NUMBER_ARGUMENTS,
    float: _NUMBER_ARGUMENTS,
    decimal.Decimal: _NUMBER_ARGUMENTS,
    list: _LIST_ARGUMENTS,
}
"""For each Python type, the keywords that limit it, and the arguments of `pydantic.Field` for them"""

_TYPES_BY_NAME: dict[str, type] = {
    "str": str,
    "int": int,
    "float": float,
    "decimal.Decimal": decimal.Decimal,
    "list": list,
}


def with_limits(type_string: str, schema: dict) -> str:
    """Annotate a type with the limits of its schema, if it has any that pydantic can check."""
    # `list[str]` is a list. Other types, such as `uuid.UUID`, have no limits: `maxLength` is about the JSON string.
    limited_type = _TYPES_BY_NAME.get(type_string.partition("[")[0])
    if limited_type is None:
        return type_string

    arguments = []
    for argument, value in _convert_schema_to_arguments(schema, limited_type).items():
        value = _normalize_value(limited_type, argument, value)
        if _is_argument_accepted(limited_type, argument, value):
            arguments.append(f"{argument}={_literal(value)}")
    return f"typing.Annotated[{type_string}, pydantic.Field({', '.join(arguments)})]" if arguments else type_string


def _convert_schema_to_arguments(schema: dict, limited_type: type) -> dict[str, typing.Any]:
    arguments = _ALLOWED_LIMIT_ARGUMENTS_BY_TYPE[limited_type]
    schema = _convert_boolean_exclusives(schema)
    return {argument: schema[keyword] for keyword, argument in arguments.items() if schema.get(keyword) is not None}


def _convert_boolean_exclusives(schema: dict) -> dict:
    """
    Convert the exclusive limits of OpenAPI 3.0, which are booleans, to those of OpenAPI 3.1, which are numbers:

    - `minimum: 5, exclusiveMinimum: true` becomes `exclusiveMinimum: 5`
    - `minimum: 5, exclusiveMinimum: false` becomes `minimum: 5`
    """
    converted = schema.copy()
    for inclusive, exclusive in (("minimum", "exclusiveMinimum"), ("maximum", "exclusiveMaximum")):
        if schema.get(exclusive) is True:
            converted[exclusive] = converted.pop(inclusive, None)
        elif schema.get(exclusive) is False:
            del converted[exclusive]
    return converted


def _normalize_value(limited_type: type, argument: str, value: typing.Any) -> typing.Any:
    # JSON schema has no difference between 5 and 5.0, but pydantic needs an int for a length or an integer field
    is_whole = isinstance(value, float) and value.is_integer()
    return int(value) if is_whole and (limited_type is int or argument in ("min_length", "max_length")) else value


def _is_argument_accepted(limited_type: type, argument_name: str, value: typing.Any) -> bool:
    if not isinstance(value, str if argument_name == "pattern" else (int, float)) or isinstance(value, bool):
        return False
    return _is_argument_accepted_by_pydantic(limited_type, argument_name, value)


@functools.lru_cache(maxsize=None, typed=True)
def _is_argument_accepted_by_pydantic(limited_type: type, argument_name: str, value: typing.Any) -> bool:
    """
    Finds out whether an argument is accepted by the `pydantic.Field` constructor.
    Logs a warning with the detailed info if not. (Each warning is only logged once, because the function is cached)
    """
    reason: object = "not a finite number" if value in (float("inf"), float("-inf")) or value != value else None
    if argument_name == "multiple_of" and value <= 0:
        reason = "not more than 0"  # pydantic accepts it, and then panics when it validates
    if reason is None:
        try:
            pydantic.create_model("Limited", value=(limited_type, pydantic.Field(**{argument_name: value})))
            return True
        except Exception as error:
            reason = error
    text = " ".join(str(reason).split())
    console.log(
        f"[yellow]Warning: the client doesn't check {argument_name}={markup.escape(ascii(value))}, "
        f"because pydantic can't: {markup.escape(ascii(text))}"
    )
    return False


def _literal(value: typing.Union[str, int, float]) -> str:
    if not isinstance(value, str):
        return repr(value)
    # In single quotes, with all quotes in it escaped: `"Name"` in a type is a reference to a class,
    # and the generator skips the text between two single quotes when it looks for names
    value_as_json = json.dumps(value, ensure_ascii=False)[1:-1]
    # A lone surrogate, e.g. from `"\ud800"` in a JSON document, can't be written to a UTF-8 file
    value_as_json = value_as_json.encode("utf-8", "backslashreplace").decode("utf-8")
    value_escaped = value_as_json.replace("'", "\\x27")
    return f"'{value_escaped}'"
