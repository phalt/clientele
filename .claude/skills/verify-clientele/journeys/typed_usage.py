"""What a type checker must say about calls to clientele functions. It is checked, never run."""

from pydantic import BaseModel
from typing_extensions import assert_type

from clientele import api

client = api.APIClient(base_url="http://localhost")


class User(BaseModel):
    name: str


@client.get("/users/{user_id}")
def get_name(result: User, user_id: int) -> str:
    return result.name


# Correct calls: `result` is clientele's, so the caller doesn't pass it
assert_type(get_name(user_id=1), str)
assert_type(get_name(1), str)


def mistakes() -> None:
    get_name(user_id="one")  # EXPECT an error: the wrong type
    get_name()  # EXPECT an error: a missing argument
    get_name(user_id=1).missing  # EXPECT an error: `str` has no such attribute
