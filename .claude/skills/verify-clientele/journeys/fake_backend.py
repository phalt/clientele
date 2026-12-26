"""Test a generated client without a server, as docs/api-testing.md says."""

from users_api import client, schemas

from clientele.testing import NetworkErrorFactory, ResponseFactory, configure_client_for_testing

fake = configure_client_for_testing(client.client)
fake.queue_response("/users/42", ResponseFactory.ok({"id": 42, "name": "Fake", "email": "fake@example.com"}))
print("queued:", repr(client.get_user(user_id=42)))
print("requests:", [(request["method"], request["url"]) for request in fake.requests])

fake.queue_error("/users", NetworkErrorFactory.timeout())
try:
    client.create_user(data=schemas.CreateUserRequest(name="Nobody", email="nobody@example.com"))
except Exception as error:
    print("queued error:", type(error).__name__)
