# Async support

Use `async def` for an async request. One client can have both sync and async functions:

<div data-run-examples hidden></div>

```python
from clientele import api
from pydantic import BaseModel

client = api.APIClient(base_url="https://api.clientele.dev")


class NewBook(BaseModel):
    title: str


class Book(BaseModel):
    id: int
    title: str


@client.post("/books")
def create_book(result: Book, data: NewBook) -> Book:
    return result


@client.get("/books/{book_id}")
async def get_book(result: Book, book_id: int) -> Book:
    return result
```

Await the call to the async function:

```python
book = create_book(data=NewBook(title="Dune"))
same_book = await get_book(book_id=book.id)
print(same_book)
#> id=1 title='Dune'
```

To send many requests at the same time, see [this example](api-examples.md#make-multiple-requests-in-parallel).
