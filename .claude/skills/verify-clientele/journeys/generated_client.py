"""Use the package that `clientele start-api -o users_api/` wrote."""

from users_api import client, schemas

print("config:", client.client.config.base_url)
created = client.create_user(data=schemas.CreateUserRequest(name="Dave", email="dave@example.com"))
print("created:", repr(created))
assert isinstance(created, schemas.UserResponse)
print("read back:", client.get_user(user_id=created.id) == created)
print("invalid id:", type(client.get_user(user_id="not-a-number")).__name__)  # type: ignore[arg-type]
