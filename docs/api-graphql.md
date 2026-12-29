# GraphQL client

`GraphQLClient` works like `APIClient`, with decorators for queries and mutations.

<div data-run-examples hidden></div>

## Basic Query

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.clientele.dev/graphql")

class Book(BaseModel):
    title: str
    author: str

class BookQueryData(BaseModel):
    book: Book

class BookQueryResponse(BaseModel):
    data: BookQueryData

@client.query("""
    query($book_id: Int!) {
        book(id: $book_id) {
            title
            author
        }
    }
""")
def get_book(result: BookQueryResponse, book_id: int) -> Book:
    return result.data.book

book = get_book(book_id=1)
print(book.title)
#> Dune
print(book.author)
#> Frank Herbert
```

How it works:

- The arguments of the function become GraphQL variables.
- The response is validated against the type of `result`.
- GraphQL puts all results in `{"data": {...}}`, so your models need the same structure.

## Basic Mutation

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.clientele.dev/graphql")

class Review(BaseModel):
    id: str
    stars: int

class AddReviewData(BaseModel):
    review: Review

class AddReviewMutationData(BaseModel):
    addReview: AddReviewData

class AddReviewMutationResponse(BaseModel):
    data: AddReviewMutationData

@client.mutation("""
    mutation($book_id: Int!, $stars: Int!, $text: String!) {
        addReview(input: {bookId: $book_id, stars: $stars, text: $text}) {
            review {
                id
                stars
            }
        }
    }
""")
def add_review(result: AddReviewMutationResponse, book_id: int, stars: int, text: str) -> Review:
    return result.data.addReview.review

review = add_review(book_id=1, stars=5, text="Needs more water")
print(review)
#> id='123' stars=5
```

## Optional Parameters

For an optional variable, use `| None = None`. A variable with the value `None` is left out of the request. It is not sent as `null`.

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.clientele.dev/graphql")

class Book(BaseModel):
    title: str
    genre: str | None = None

class BooksQueryData(BaseModel):
    books: list[Book]

class BooksQueryResponse(BaseModel):
    data: BooksQueryData

@client.query("""
    query($author: String!, $genre: String) {
        books(author: $author, genre: $genre) {
            title
            genre
        }
    }
""")
def search_books(result: BooksQueryResponse, author: str, genre: str | None = None) -> list[Book]:
    return result.data.books

# Without the optional parameter, genre is not in the variables
print(len(search_books(author="Isaac Asimov")))
#> 5

# With it, genre is in the variables
for book in search_books(author="Isaac Asimov", genre="robots"):
    print(book.title)
#> I, Robot
#> The Caves of Steel
#> The Last Question
```

## Async Support

Use `async def` for queries and mutations:

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.clientele.dev/graphql")

class Book(BaseModel):
    title: str
    author: str

class BookQueryData(BaseModel):
    book: Book

class BookQueryResponse(BaseModel):
    data: BookQueryData

@client.query("""
    query($book_id: Int!) {
        book(id: $book_id) {
            title
            author
        }
    }
""")
async def get_book(result: BookQueryResponse, book_id: int) -> Book:
    return result.data.book

# Use with await
book = await get_book(book_id=1)
print(book)
#> title='Dune' author='Frank Herbert'
```

### Async Mutations

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.clientele.dev/graphql")

class Review(BaseModel):
    id: str
    stars: int

class AddReviewData(BaseModel):
    review: Review

class AddReviewMutationData(BaseModel):
    addReview: AddReviewData

class AddReviewMutationResponse(BaseModel):
    data: AddReviewMutationData

@client.mutation("""
    mutation($book_id: Int!, $stars: Int!, $text: String) {
        addReview(input: {bookId: $book_id, stars: $stars, text: $text}) {
            review {
                id
                stars
            }
        }
    }
""")
async def add_review(result: AddReviewMutationResponse, book_id: int, stars: int, text: str | None) -> Review:
    return result.data.addReview.review

# Use with await
review = await add_review(book_id=1, stars=5, text=None)
print(review)
#> id='123' stars=5
```

## Inspecting the Response

Declare a `response` parameter after `result` to get the HTTP response:

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient
from clientele.http import Response

client = GraphQLClient(base_url="https://api.clientele.dev/graphql")

class Book(BaseModel):
    title: str

class BookQueryData(BaseModel):
    book: Book

class BookQueryResponse(BaseModel):
    data: BookQueryData

@client.query("""
    query($book_id: Int!) {
        book(id: $book_id) {
            title
        }
    }
""")
def get_book(result: BookQueryResponse, response: Response, book_id: int) -> Book:
    print(f"Status: {response.status_code}")
    print(f"Type: {response.headers['content-type']}")
    return result.data.book

book = get_book(book_id=1)
#> Status: 200
#> Type: application/json
```

## Working with Raw Dicts

Use `result: dict` to get the JSON without validation:

```python
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.clientele.dev/graphql")

@client.query("""
    query($book_id: Int!) {
        book(id: $book_id) {
            title
            author
        }
    }
""")
def get_book(result: dict, book_id: int) -> dict:
    return result["data"]["book"]

book = get_book(book_id=1)
print(book["title"])
#> Dune
print(book["author"])
#> Frank Herbert
```

## Configuration

`GraphQLClient` has the same [options](api-configuration.md) as `APIClient`:

```python
from clientele.graphql import GraphQLClient
from clientele.api import BaseConfig

config = BaseConfig(
    base_url="https://api.clientele.dev/graphql",
    headers={"Authorization": "Bearer YOUR_TOKEN"},
)

client = GraphQLClient(config=config)
```

Close the client when you are done:

```python
# Sync
client.close()

# Async
await client.aclose()
```
