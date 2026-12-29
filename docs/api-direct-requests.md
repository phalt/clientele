# Direct requests

Use `client.request` to send a request without a decorated function. The response is still validated.

<div data-run-examples hidden></div>

## GET requests

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://api.clientele.dev")

class Book(BaseModel):
    title: str
    author: str

result = client.request(
    "GET",
    "/books/{book_id}",
    response_map={200: Book},
    book_id=1,
)
print(result)
#> title='Dune' author='Frank Herbert'
```

- `response_map` is required.
- Other keyword arguments, such as `book_id`, fill the path.
- Use `query={...}` for query parameters.

## POST requests

```python
class NewBook(BaseModel):
    title: str
    author: str

result = client.request(
    "POST",
    "/books",
    response_map={201: Book},
    data=NewBook(title="My first novel", author="Ada"),
)
print(result)
#> title='My first novel' author='Ada'
```

## Async

`await client.arequest(...)` takes the same arguments.

## Trade-offs

Use this for one-off requests. For the operations that your code calls often, write a decorated function:

- Type checkers can't check the path and query arguments of a direct request, or the type that it returns.
- Direct requests can't stream a response.
