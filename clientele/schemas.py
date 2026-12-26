from __future__ import annotations

import decimal
import typing

import pydantic

_Item = typing.TypeVar("_Item")

# A `Decimal` in a schema with `type: number`. Pydantic writes a `Decimal` to JSON as a string.
DecimalNumber = typing.Annotated[
    decimal.Decimal, pydantic.PlainSerializer(float, return_type=float, when_used="json-unless-none")
]


class ListResponse(pydantic.RootModel[list[_Item]]):
    """Base class for array response schemas. Provides list-like access to the root list."""

    def __len__(self) -> int:
        return len(self.root)

    def __getitem__(self, index: int) -> _Item:
        return self.root[index]

    def __iter__(self) -> typing.Iterator[_Item]:  # ty: ignore[invalid-method-override]
        return iter(self.root)
