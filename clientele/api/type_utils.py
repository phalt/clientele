from __future__ import annotations

import inspect
import types
import typing
from collections import abc

import pydantic
import typing_extensions

_TYPE_ALIASES = (typing_extensions.TypeAliasType, getattr(typing, "TypeAliasType", typing_extensions.TypeAliasType))


def union_members(annotation: typing.Any) -> list[typing.Any]:
    """
    The members of a union, at any depth and without `Annotated` and `type` aliases.
    A list of one if the annotation is not a union.
    """
    while True:
        origin = typing.get_origin(annotation)
        if origin is typing.Annotated:
            annotation = typing.get_args(annotation)[0]
        elif isinstance(annotation, _TYPE_ALIASES):
            annotation = annotation.__value__
        elif isinstance(origin, _TYPE_ALIASES):
            annotation = origin.__value__[typing.get_args(annotation)]
        else:
            break
    if origin in (typing.Union, types.UnionType):
        return [member for arg in typing.get_args(annotation) for member in union_members(arg)]
    return [annotation]


def is_discriminated_union(adapter: pydantic.TypeAdapter[typing.Any]) -> bool:
    """True if the item itself is a discriminated union, not only something inside it."""
    schema: typing.Any = adapter.core_schema
    definitions = {}
    while True:
        if schema["type"] == "definitions":
            definitions.update({definition["ref"]: definition for definition in schema["definitions"]})
            schema = schema["schema"]
        elif schema["type"] == "definition-ref":
            schema = definitions[schema["schema_ref"]]
        else:
            return schema["type"] == "tagged-union"


def is_typeddict(annotation: typing.Any) -> bool:
    # typing.is_typeddict misses typing_extensions.TypedDict, which pydantic requires below 3.12.
    return typing_extensions.is_typeddict(annotation)


def is_pydantic_model(annotation: typing.Any) -> bool:
    """Check if annotation is a Pydantic BaseModel class."""
    return inspect.isclass(annotation) and issubclass(annotation, pydantic.BaseModel)


def is_list_of_pydantic_model(annotation: typing.Any) -> bool:
    """Check if annotation is list[<BaseModel subclass>] (a GenericAlias, not a class)."""
    if typing.get_origin(annotation) is not list:
        return False
    args = typing.get_args(annotation)
    return bool(args) and is_pydantic_model(args[0])


def is_streaming_type(annotation: typing.Any) -> bool:
    """True for Stream[T], AsyncStream[T], Iterator[T] and AsyncIterator[T]. A stream is not a generator."""
    origin = typing.get_origin(annotation)
    return (
        inspect.isclass(origin)
        and issubclass(origin, (abc.Iterator, abc.AsyncIterator))
        and not issubclass(origin, (abc.Generator, abc.AsyncGenerator))
    )


def get_streaming_inner_type(annotation: typing.Any) -> typing.Any:
    """
    Extract T from a streaming type, such as Iterator[T] or Stream[T].

    Args:
        annotation: The streaming type annotation

    Returns:
        The inner type or None if not found
    """
    if not is_streaming_type(annotation):
        return None

    args = typing.get_args(annotation)
    return args[0] if args else None


def is_async_streaming_type(annotation: typing.Any) -> bool:
    """
    Check specifically for async streaming types.

    Args:
        annotation: The type annotation to check

    Returns:
        True if the annotation is AsyncStream, AsyncIterator or AsyncGenerator
    """
    origin = typing.get_origin(annotation)
    return inspect.isclass(origin) and issubclass(origin, abc.AsyncIterator)


def validate_typeddict(typeddict_class: type[typing.Any], payload: typing.Any) -> dict[str, typing.Any]:
    """
    Validate payload as a TypedDict.

    TypedDicts don't have runtime validation like Pydantic models,
    so we just ensure the payload is a dict and return it.
    The type checker will verify the structure at static analysis time.
    """
    if not isinstance(payload, dict):
        raise TypeError(f"Expected dict for TypedDict {typeddict_class.__name__}, got {type(payload).__name__}")
    return payload


def validate_model(model_class: type[pydantic.BaseModel], payload: typing.Any) -> pydantic.BaseModel:
    """Validate payload using a Pydantic model."""
    return model_class.model_validate(payload)
