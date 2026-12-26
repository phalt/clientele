# Test without a server

`configure_client_for_testing` replaces a client's HTTP backend with a fake one, so users can test their code with queued responses and errors.

## Sub-features

- `fake-response` returns a queued response through the normal validation.
- `fake-requests` records what would have been sent.
- `fake-error` raises a queued network error.

## How to get to it (user POV)

- `clientele.testing`: `configure_client_for_testing`, `ResponseFactory`, `NetworkErrorFactory`

## Driving it with sandbox.py

Preconditions: the baseline, and `users_api/` from the first step of [Generate a client](generate-client.md).

- **Count the requests.** `wc -l < $RUN/evidence/requests.jsonl`.
- **Use the fake.** `sandbox exec $RUN fake -- python fake_backend.py`. It prints the queued user as a `UserResponse`, `requests: [('GET', '/users/42')]`, and `queued error: TimeoutError`.
- **No traffic.** Count the requests again. The number is the same.

## Gotchas

- `configure_client_for_testing` takes the `APIClient`. In a generated package that is `client.client`, not the `client` module.
- A queued path matches any URL that contains it: `/users/1` also answers `/users/123`. The longest queued path wins.
