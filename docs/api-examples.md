# Clientele by example

Each example is complete. Copy it and run it: the server at [api.clientele.dev](https://api.clientele.dev) is public, and has books to try Clientele with. A line that starts with `#>` is what the example prints.

<div data-run-examples hidden></div>

## GET request

```python
from clientele import api

client = api.APIClient(base_url="https://api.clientele.dev")

@client.get("/books/{book_id}")
def get_book(result: dict, book_id: int) -> dict:
    return result


print(get_book(book_id=1))
#> {'id': 1, 'title': 'Dune', 'author': 'Frank Herbert', 'year': 1965, 'genre': 'space', 'in_stock': True}
```

- `result: dict` gives you the JSON without validation.

## Receive specific data in result

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://api.clientele.dev")


class Book(BaseModel):
    id: int
    title: str


@client.get("/books/{book_id}")
def get_book(result: Book, book_id: int) -> Book:
    return result


print(get_book(book_id=1))
#> id=1 title='Dune'
```

- Pydantic validates the response against the model.
- The result has only the fields that the model declares.

## Return specific data after result

```python
from clientele import api

client = api.APIClient(base_url="https://api.clientele.dev")

@client.get("/books/{book_id}")
def get_book_title(result: dict, book_id: int) -> str:
    return result["title"]


print(get_book_title(book_id=1))
#> Dune
```

- The function can return a different type from `result`.
- You can also use the body of the function to log or store the result.

## Query parameters

### Using parameters

```python
from clientele import api

client = api.APIClient(base_url="https://api.clientele.dev")


@client.get("/books")
def list_books(result: list[dict], limit: int, offset: int) -> list[dict]:
    return result
```

```python
for book in list_books(limit=3, offset=10):
    print(book["title"])
#> Last and First Men
#> Brave New World
#> Nightfall
```

- Parameters that are not in the path become query parameters.
- A parameter with the value `None` is not sent.

### Using query dict

```python
from clientele import api

client = api.APIClient(base_url="https://api.clientele.dev")


@client.get("/books")
def list_books(result: list[dict]) -> list[dict]:
    return result
```

```python
for book in list_books(query={"limit": 3, "offset": 10}):
    print(book["title"])
#> Last and First Men
#> Brave New World
#> Nightfall
```

- `query` works on every function. You don't declare it in the signature.

### Using aliases

If the API uses a name that is not a good Python name, such as `orderBy`, set an alias:

```python
from typing import Annotated

from clientele import api

client = api.APIClient(base_url="https://api.clientele.dev")


@client.get("/books")
def list_books(result: list[dict], order_by: Annotated[str, api.Query(alias="orderBy")]) -> list[dict]:
    return result
```

```python
for book in list_books(order_by="year"):
    print(book["year"], book["title"])
#> 1818 Frankenstein
#> 1864 Journey to the Centre of the Earth
#> 1870 Twenty Thousand Leagues Under the Seas
#> 1895 The Time Machine
#> 1896 The Island of Doctor Moreau
```

- The request has `?orderBy=year`.
- Clients generated from an OpenAPI schema have aliases for all names that are not snake_case.

## POST request

```python
from clientele import api

client = api.APIClient(base_url="https://api.clientele.dev")


@client.post("/post")
def post_input_data(result: dict, data: dict) -> dict:
    return result["json"]


print(post_input_data(data={"title": "Dune"}))
#> {'title': 'Dune'}
```

- `data` is sent as JSON.
- `/post` returns what it received.
- PUT, PATCH and DELETE work in the same way.

## Data validation

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://api.clientele.dev")


class InputData(BaseModel):
    name: str
    email: str


@client.post("/post")
def post_input_data(result: dict, data: InputData) -> dict:
    return result["json"]


print(post_input_data(data=InputData(name="Ada", email="ada@example.com")))
#> {'name': 'Ada', 'email': 'ada@example.com'}
```

- Pydantic validates `data` before the request is sent.

## Forms, files and raw content

A body is sent as JSON, unless you set `content_type`:

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://api.clientele.dev")


class Login(BaseModel):
    username: str
    password: str


class Upload(BaseModel):
    title: str
    file: bytes


@client.post("/post", content_type="application/x-www-form-urlencoded")
def login(result: dict, data: Login) -> dict:
    return result["form"]


@client.post("/post", content_type="multipart/form-data")
def upload(result: dict, data: Upload) -> dict:
    return result["files"]


@client.put("/put", content_type="image/png")
def put_image(result: dict, data: bytes) -> str:
    return result["headers"]["Content-Type"]


print(login(data=Login(username="ada", password="secret")))
#> {'username': 'ada', 'password': 'secret'}
print(upload(data=Upload(title="Dune", file=b"A beginning is a time")))
#> {'file': '21 bytes'}
print(put_image(data=b"PNG"))
#> image/png
```

- A form takes a model or a `dict`. A list is sent as a repeated field, and `None` is left out.
- In a `multipart/form-data` body, `bytes` are sent as a file that has the name of its field.
- Any other content type takes `str` or `bytes`, and sends it as it is.
- The whole body is held in memory.
- Clients generated from an OpenAPI document set `content_type` when an operation doesn't accept JSON.

## Inspect HTTP responses

```python
from clientele import api
from clientele.http import Response

client = api.APIClient(base_url="https://api.clientele.dev")


@client.get("/books/{book_id}")
def get_book(result: dict, response: Response, book_id: int) -> dict:
    print(response.status_code, response.headers["content-type"])
    return result


get_book(book_id=1)
#> 200 application/json
```

- Declare a `response` parameter after `result` to get the `clientele.http.Response`.

## Control response parsing

### Using a callback

```python
from clientele import api
from clientele.http import Response

client = api.APIClient(base_url="https://api.clientele.dev")


def parse_response_myself(response: Response) -> dict:
    data = response.json()
    return {
        "my_custom_key": data["title"],
    }


@client.get("/books/{book_id}", response_parser=parse_response_myself)
def get_book(result: dict, book_id: int) -> str:
    return result["my_custom_key"]


print(get_book(book_id=1))
#> Dune
```

- `response_parser` replaces the parsing and the validation of the response.
- Its return type must match the type of `result`.

### Using strong types

```python
from clientele import api
from clientele.http import Response
from pydantic import BaseModel

client = api.APIClient(base_url="https://api.clientele.dev")


class MyResult(BaseModel):
    custom_key: str


def parse_response_myself(response: Response) -> MyResult:
    data = response.json()
    return MyResult(
        custom_key=data["title"],
    )


@client.get("/books/{book_id}", response_parser=parse_response_myself)
def get_book(result: MyResult, book_id: int) -> str:
    return result.custom_key


print(get_book(book_id=1))
#> Dune
```

### Using a map

```python
from pydantic import BaseModel

from clientele import api

client = api.APIClient(base_url="https://api.clientele.dev")


class Book(BaseModel):
    title: str


class NotFound(BaseModel):
    error: str


@client.get("/books/{book_id}", response_map={200: Book, 404: NotFound})
def get_book(result: Book | NotFound, book_id: int) -> Book | NotFound:
    return result


print(get_book(book_id=1))
#> title='Dune'
print(get_book(book_id=999))
#> error='Book not found'
```

- `response_map` gives each status code its own model.
- A status code that is not in the map raises `clientele.api.APIException`.

## Handling errors

```python
from pydantic import BaseModel

from clientele import api

client = api.APIClient(base_url="https://api.clientele.dev")


class Book(BaseModel):
    title: str


@client.get("/books/{book_id}", response_map={200: Book})
def get_book(result: Book, book_id: int) -> Book:
    return result


try:
    get_book(book_id=999)
except api.APIException as e:
    print(e.response.status_code, e.response.json())
#> 404 {'error': 'Book not found', 'code': 404}
```

- With a `response_map`, a status code that is not in it raises `APIException`.
- Without one, a 4xx or 5xx status code raises `HTTPStatusError`, a subclass of `APIException`.
- See [Exception handling](api-exceptions.md) for more.

## Configuration

### Using BaseConfig

```python
from clientele import api

my_config = api.BaseConfig(base_url="https://api.clientele.dev")

client = api.APIClient(config=my_config)


@client.get("/get")
def my_function(result: dict) -> str:
    return result["url"]


print(my_function())
#> https://api.clientele.dev/get
```

- `BaseConfig` has the options for timeouts, headers, redirects and more.

### Custom headers

```python
from clientele import api

my_config = api.BaseConfig(
    base_url="https://api.clientele.dev",
    headers={"Custom-Header": "Hello, Clientele!"}
)

client = api.APIClient(config=my_config)


@client.get("/get")
def return_headers(result: dict) -> str:
    """This path returns the headers it received."""
    return result["headers"]["Custom-Header"]


print(return_headers())
#> Hello, Clientele!
```

- See all the options in [Configuration](api-configuration.md).

## Async

### Make multiple requests in parallel

```python
import asyncio
from clientele import api

client = api.APIClient(base_url="https://api.clientele.dev")


@client.get("/books/{book_id}")
async def get_title(result: dict, book_id: int) -> str:
    return result["title"]


async def get_all_titles() -> list[str]:
    return await asyncio.gather(*[get_title(book_id=i) for i in range(1, 46)])
```

```python
titles = await get_all_titles()
print(len(titles), titles[41])
#> 45 The Hitchhiker's Guide to the Galaxy
```

- This example sends 45 requests in parallel.
- In a file, use `asyncio.run(get_all_titles())` in place of `await`. The Python prompt that `python -m asyncio` starts, and Jupyter, accept `await` as it is.

## Caching

### Cache a function

```python
from clientele import api, cache

client = api.APIClient(base_url="https://api.clientele.dev")


@cache.memoize(ttl=300)  # Cache for 5 minutes
@client.get("/books/{book_id}")
def get_book(result: dict, book_id: int) -> dict:
    print("The server answered")
    return result
```

```python
dune = get_book(book_id=1)
#> The server answered
dune_again = get_book(book_id=1)  # From the cache: no request
```

### Caching Paginated Results

```python
from clientele import api, cache

client = api.APIClient(base_url="https://api.clientele.dev")


@cache.memoize(ttl=300)
@client.get("/books")
def list_books(result: list[dict], limit: int, offset: int) -> list[dict]:
    print(f"The server answered for offset {offset}")
    return result
```

```python
# Each limit/offset combination is cached separately
page1 = list_books(limit=20, offset=0)
#> The server answered for offset 0
page2 = list_books(limit=20, offset=20)
#> The server answered for offset 20
page1_again = list_books(limit=20, offset=0)  # From the cache
```

### Set the cache key

```python
from clientele import api, cache

client = api.APIClient(base_url="https://api.clientele.dev")


@cache.memoize(ttl=300, key=lambda book_id: f"book:{book_id}")
@client.get("/books/{book_id}")
def get_title(result: dict, book_id: int) -> str:
    print("The server answered")
    return result["title"]
```

```python
for _ in range(100):
    title = get_title(book_id=42)  # Sends one request
#> The server answered
print(title)
#> The Hitchhiker's Guide to the Galaxy
```

See [Caching](api-cache.md) for more.

## Streaming

### Stream lines of JSON

```python
from typing import AsyncIterator

from clientele import api
from pydantic import BaseModel


client = api.APIClient(base_url="https://api.clientele.dev")


class Event(BaseModel):
    id: int
    url: str


@client.get("/stream/{n}", streaming_response=True)
async def stream_events(result: AsyncIterator[Event], n: int) -> AsyncIterator[Event]:
    return result
```

```python
async for event in await stream_events(n=4):
    print(event)
#> id=0 url='https://api.clientele.dev/stream/4'
#> id=1 url='https://api.clientele.dev/stream/4'
#> id=2 url='https://api.clientele.dev/stream/4'
#> id=3 url='https://api.clientele.dev/stream/4'
```

See [Streaming](api-stream.md) for more.

## WebSockets

The first type in `WebSocket[...]` is what you receive, and the second is what you send. This server sends each message back. The default HTTP backend needs `pip install "clientele[ws]"`.

```python
from clientele import api
from clientele.api import WebSocket
from pydantic import BaseModel

client = api.APIClient(base_url="https://api.clientele.dev")


class Note(BaseModel):
    text: str


@client.websocket("/echo")
def echo(result: WebSocket[Note, Note]) -> WebSocket[Note, Note]:
    return result


with echo() as socket:
    socket.send(Note(text="Hello"))
    print(socket.receive(timeout=5))
#> text='Hello'
```

See [WebSockets](api-websocket.md) for `async` functions, several message types and errors.

## Direct requests

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://api.clientele.dev")

class Book(BaseModel):
    title: str
    author: str


book = client.request("GET", "/books/{book_id}", response_map={200: Book}, book_id=1)
print(book)
#> title='Dune' author='Frank Herbert'
```

See [direct requests](api-direct-requests.md) for more.
