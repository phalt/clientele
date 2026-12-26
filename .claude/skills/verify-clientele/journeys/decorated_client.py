"""A hand-written client: sync, async, a POST body, and an undocumented error."""

import asyncio
import os

from pydantic import BaseModel

from clientele import api, http

client = api.APIClient(base_url=os.environ["TARGET_URL"])


class User(BaseModel):
    id: int
    name: str
    email: str


class NewUser(BaseModel):
    name: str
    email: str


@client.get("/users/{user_id}")
def get_name(result: User, user_id: int) -> str:
    return result.name


@client.get("/users")
async def list_users(result: list[User]) -> list[User]:
    return result


@client.post("/users")
def create_user(result: User, data: NewUser) -> User:
    return result


@client.get("/missing")
def missing(result: dict[str, object]) -> dict[str, object]:
    return result


print("sync:", get_name(user_id=1))
created = create_user(data=NewUser(name="Carol", email="carol@example.com"))
print("created:", repr(created))
print("read back:", asyncio.run(list_users())[-1] == created)
try:
    missing()
except http.HTTPStatusError as error:
    print("error:", error)
