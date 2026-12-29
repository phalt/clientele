# LLM tools

You can give a Clientele function to an LLM as a tool. The agent framework reads the function's name, docstring and typed parameters, and describes them to the model.

<div data-run-examples hidden></div>

## Example

```python
# books.py
from typing import Annotated, Literal

from clientele import api
from pydantic import BaseModel, Field

client = api.APIClient(base_url="https://api.clientele.dev")


class Book(BaseModel):
    id: int
    title: str
    in_stock: bool


class NewOrder(BaseModel):
    book_id: int = Field(description="The ID from search_books.")
    quantity: int = Field(ge=1, le=10)


class Order(BaseModel):
    id: int
    status: str


@client.get("/books")
def search_books(
    result: list[Book],
    q: Annotated[str, Field(description="Words from the title.")],
    genre: Literal["dystopia", "robots", "space"] | None = None,
    limit: Annotated[int, Field(ge=1, le=20)] = 5,
) -> list[Book]:
    """Search the catalogue. Use this first to find the ID of a book."""
    return result


@client.post("/orders")
def create_order(result: Order, data: NewOrder) -> Order:
    """Order copies of one book."""
    return result
```

Call the functions yourself first:

```python
for book in search_books(q="robot"):
    print(book)
#> id=15 title='I, Robot' in_stock=True
print(create_order(data=NewOrder(book_id=1, quantity=2)))
#> id=9 status='paid'
```

The model sees `q`, `genre` and `limit`. Clientele [removes `result` from the signature](injected-parameters.md), so the model does not see it.

## Give the functions to a framework

=== "Pydantic AI"

    ```python {.no-run}
    from pydantic_ai import Agent

    from books import create_order, search_books

    agent = Agent("anthropic:claude-opus-5-6", tools=[search_books, create_order])
    print(agent.run_sync("Order two copies of Dune").output)
    ```

=== "OpenAI Agents SDK"

    ```python {.no-run}
    from agents import Agent, Runner, function_tool

    from books import create_order, search_books

    agent = Agent(name="Bookshop", tools=[function_tool(search_books), function_tool(create_order)])
    print(Runner.run_sync(agent, "Order two copies of Dune").final_output)
    ```

=== "MCP server"

    ```python {.no-run}
    from mcp.server import MCPServer

    from books import create_order, search_books

    mcp = MCPServer("Bookshop")
    mcp.tool()(search_books)
    mcp.tool()(create_order)

    if __name__ == "__main__":
        mcp.run()
    ```

    This example needs version 2 of the `mcp` package.

=== "Anthropic SDK"

    ```python {.no-run}
    from anthropic import Anthropic, beta_tool

    from books import search_books


    @beta_tool
    def find_books(q: str) -> str:
        """Search the catalogue."""
        return "\n".join(book.model_dump_json() for book in search_books(q=q))


    runner = Anthropic().beta.messages.tool_runner(
        model="claude-opus-5-6",
        max_tokens=1024,
        tools=[find_books],
        messages=[{"role": "user", "content": "Do you have Dune?"}],
    )
    print(runner.until_done().content)
    ```

    A tool must return text here, so this example has a small function that turns the models into JSON. If your Clientele function returns a `str`, use `beta_tool(my_function)`.

All four frameworks accept async functions. With the Anthropic SDK, use `beta_async_tool` and `AsyncAnthropic`.

## Tips

### Describe parameters with `Field`

In the docstring, tell the model what the function does and when to use it. Describe each parameter with `Annotated[..., Field(description=...)]`. The `mcp` package does not read parameter descriptions from an `Args:` section in the docstring.

Use `Literal`, `ge` and `le` to limit the values. The framework checks them before it calls your function, so a wrong value does not reach the API. Clientele does not check them when you call the function yourself.

### Return only what the model needs

Every field that you return uses tokens. Pydantic drops the fields that are not in your model. You can also return one part of `result`:

```python
@client.get("/books/{book_id}")
def is_in_stock(result: Book, book_id: int) -> bool:
    """Check if a book is in stock."""
    return result.in_stock


print(is_in_stock(book_id=1))
#> True
```

### Return the errors that the model can act on

A 4xx or 5xx response raises an exception. Pydantic AI then stops the run. The other three frameworks tell the model that the tool failed, but not the status code.

Use `response_map` to return the error as a value. The model can read it and try something else:

```python
class NotFound(BaseModel):
    error: str


@client.get("/books/{book_id}", response_map={200: Book, 404: NotFound})
def get_book(result: Book | NotFound, book_id: int) -> Book | NotFound:
    """Get one book by its ID."""
    return result


print(get_book(book_id=999))
#> error='Book not found'
```

### Keep secrets and user IDs out of the parameters

The model can see and choose every parameter. Put credentials in the [configuration of the client](api-authentication.md).

Some values must come from your application, such as the ID of the user who is logged in. Write a function without that parameter, so that the model can't choose it:

```python
@client.get("/users/{user_id}/orders")
def list_orders(result: list[Order], user_id: int) -> list[Order]:
    return result


def tools_for(user_id: int) -> list:
    def my_orders() -> list[Order]:
        """List the orders of the current user."""
        return list_orders(user_id=user_id)

    return [my_orders]


[my_orders] = tools_for(user_id=7)
print(my_orders())
#> [Order(id=70, status='paid'), Order(id=71, status='sent')]
```

### Ask before a write

A model can call a tool at the wrong time, or twice. Give it only the functions that it needs, and ask a person before it changes something:

- Pydantic AI: `Tool(create_order, requires_approval=True)`. See [deferred tools](https://pydantic.dev/docs/ai/tools-toolsets/deferred-tools/).
- OpenAI Agents SDK: `function_tool(create_order, needs_approval=True)`. See [human in the loop](https://openai.github.io/openai-agents-python/human_in_the_loop).
- MCP: `mcp.tool(annotations=ToolAnnotations(destructive_hint=True))(create_order)`. This is a hint. The application that uses your server decides whether to ask.

### Cache and retry reads

A model can repeat a call, and `memoize` answers the second one without a request. [`@cache.memoize`](api-cache.md) and [`@retries.retry`](api-retries.md) keep the signature, so the function still works as a tool:

```python
from clientele import cache, retries


@cache.memoize(ttl=300)
@retries.retry(attempts=3)
@client.get("/genres")
def list_genres(result: list[str]) -> list[str]:
    """List the genres in the catalogue."""
    return result


print(list_genres())
#> ['adventure', 'aliens', 'dystopia', 'experiments', 'robots', 'space', 'time-travel']
```

Don't retry a `POST`, unless the API can ignore a duplicate.

### Read a stream to the end

A tool returns one finished value. If the function is [streamed](api-stream.md), join the items before you return:

```python
class Token(BaseModel):
    text: str


@client.get("/books/{book_id}/summary", streaming_response=True)
def summarise(result: api.Stream[Token], book_id: int) -> str:
    """Summarise a book."""
    return "".join(token.text for token in result)


print(summarise(book_id=1))
#> A young noble must survive on the desert planet that every empire needs.
```

### Test without a model

Call the functions in your tests with the [fake backend](api-testing.md). You don't need a model or a network:

```python
from books import NewOrder, client, create_order
from clientele.testing import ResponseFactory, configure_client_for_testing


def test_create_order():
    fake = configure_client_for_testing(client)
    fake.queue_response("/orders", ResponseFactory.created({"id": 9, "status": "paid"}))

    assert create_order(data=NewOrder(book_id=1, quantity=2)).status == "paid"


test_create_order()
```
