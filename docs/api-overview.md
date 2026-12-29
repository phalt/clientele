# Documentation

<div data-run-examples hidden></div>

## HTTP GET example

```python
from pydantic import BaseModel
from clientele import api as clientele_api

client = clientele_api.APIClient(base_url="https://api.clientele.dev")

class User(BaseModel):
    id: int
    name: str
    email: str

@client.get("/users/{user_id}")
def get_user(result: User, user_id: int, include_details: bool = True) -> User:
    return result

user = get_user(42)
print(user)
#> id=42 name='Grace' email='grace42@example.com'
```

How it works:

- Path parameters inside `{}` are filled from the function arguments (e.g. `user_id`).
- Any remaining keyword arguments (like `include_details` above) become query parameters, but you can also provide a dict function parameter `query={...}` instead.
- `result` is required. Its annotation (`User`) is the type of the response body. Callers never pass it: Clientele fills it when the response arrives.
- The function can return the result, or anything else. See [Return value](#return-value).

## HTTP POST example

```python
from typing import TypedDict
from pydantic import BaseModel
from clientele import api as clientele_api

client = clientele_api.APIClient(base_url="https://api.clientele.dev")

# Using Pydantic models
class CreateUserRequest(BaseModel):
    name: str

class User(BaseModel):
    id: int
    name: str

@client.post("/users")
def create_user(result: User, data: CreateUserRequest) -> User:
    return result

user = create_user(data=CreateUserRequest(name="Ada"))
print(user)
#> id=1 name='Ada'

# Or use TypedDict for the `data` and `result` parameters
class CreateUserRequestDict(TypedDict):
    name: str

class UserDict(TypedDict):
    id: int
    name: str

@client.post("/users")
def create_user_with_dict(result: UserDict, data: CreateUserRequestDict) -> UserDict:
    return result

# Pass dict directly - no instantiation needed
user = create_user_with_dict(data={"name": "Ada"})
print(user["name"])
#> Ada

```

How request bodies work (POST, PUT, PATCH and DELETE):

- Pass the request body as the `data` keyword argument.
- The `data` parameter can be a Pydantic model or a TypedDict.
- For Pydantic models, the data is validated and sent as JSON.
- For TypedDict, the data is sent as it is, without validation.
- On Python 3.11, import `TypedDict` from `typing_extensions` if you nest it in another type, such as `result: list[UserDict]`. Pydantic does not support `typing.TypedDict` there before Python 3.12.

## PUT, PATCH, and DELETE examples

```python
from pydantic import BaseModel
from clientele import api as clientele_api

client = clientele_api.APIClient(base_url="https://api.clientele.dev")

class UpdateUser(BaseModel):
    name: str
    email: str

class PatchNameUser(BaseModel):
    name: str

class User(BaseModel):
    id: int
    name: str

# PUT with a full body
@client.put("/users/{user_id}")
def update_user(result: User, user_id: int, *, data: UpdateUser) -> User:
    return result

updated = update_user(1, data=UpdateUser(name="New Name", email="test@foo.com"))
print(updated)
#> id=1 name='New Name'

# PATCH with partial data
@client.patch("/users/{user_id}")
def patch_user_name(result: User, user_id: int, *, data: PatchNameUser) -> User:
    return result

patched = patch_user_name(1, data=PatchNameUser(name="New Name"))
print(patched)
#> id=1 name='New Name'

# DELETE that returns an empty response body
@client.delete("/users/{user_id}")
def delete_user(result: None, user_id: int) -> None:
    return result

delete_user(1)
```

## Return value

`result` is what the API returns. Your function can return something else:

```python
class User(BaseModel):
    id: int
    name: str
    email: str

# Return the result directly (most common)
@client.get("/users/{user_id}")
def get_user(result: User, user_id: int) -> User:
    return result

# Return a derived value
@client.get("/users/{user_id}")
def get_user_email(result: User, user_id: int) -> str:
    return result.email

# Return multiple values as a tuple
@client.post("/users")
def add_user(result: User, data: dict) -> tuple[User, str]:
    return result, "success"

print(get_user(1))
#> id=1 name='Ada' email='ada1@example.com'
print(get_user_email(1))
#> ada1@example.com
print(add_user(data={"name": "Ada"}))
#> (User(id=1, name='Ada', email='1@example.com'), 'success')
```

## Injected parameters

Clientele passes these parameters to your function when the response arrives:

- `result` (required): the response body, as the type in its annotation.
- `response` (optional): the `clientele.http.Response`, for its status, headers and raw body.

Put `result` first in the signature, then `response`, then the parameters that callers pass. For the reason, and for the mypy plugin, see [Injected parameters & typing](injected-parameters.md).

## Response parsing rules

- If the response has a JSON content type, the payload is decoded from JSON.
- If the response type is not JSON then a `str` is returned.
- Empty body responses return `None`.
- A Pydantic model in the annotation of `result` validates the data. A TypedDict gives type hints only.

## Custom response parsing

- Pass a function as `response_parser` to parse the response yourself.
- It gets the `clientele.http.Response`.
- Its return type must match the type of `result`.
- You can't use `response_parser` and `response_map` (see below) together.

Example:

```python
from clientele import api as clientele_api
from clientele.http import Response
from pydantic import BaseModel

client = clientele_api.APIClient(base_url="https://api.clientele.dev")

class CustomResponseParserResponse(BaseModel):
    name: str
    other_value: str

# A custom handler for parsing the response
def custom_parser(response: Response) -> CustomResponseParserResponse:
    data = response.json()
    return CustomResponseParserResponse(name=data["name"], other_value="other value")

# The type of `result` must match
@client.get("/users/{user_id}", response_parser=custom_parser)
def get_user_custom_response(result: CustomResponseParserResponse, user_id: int) -> str:
    return f"{result.name}, {result.other_value}"

print(get_user_custom_response(1))
#> Ada, other value
```

## Handling multiple response bodies and status codes

An API often returns a different body for each status code. Use `response_map` to give each status code its own type:

```python
from pydantic import BaseModel
from clientele import api as clientele_api

client = clientele_api.APIClient(base_url="https://api.clientele.dev")

class User(BaseModel):
    id: int
    name: str

class NotFoundError(BaseModel):
    error: str
    code: int

@client.get(
    "/users/{user_id}",
    response_map={
        200: User,
        404: NotFoundError,
    }
)
def get_user(result: User | NotFoundError, user_id: int) -> User | NotFoundError:
    return result

# Returns User for 200 responses
user = get_user(1)
match user:
    case User():
        print(f"Found user: {user.name}")
    case NotFoundError():
        print(f"Error: {user.error}")
#> Found user: Ada

# For unexpected status codes, clientele.api.APIException is raised
try:
    get_user(-999)  # This server returns 500 for a negative ID
except clientele_api.APIException as e:
    print(f"Unexpected status: {e.response.status_code}")
    print(f"Reason: {e.reason}")
#> Unexpected status: 500
#> Reason: Unexpected status code 500. Expected one of: 200, 404
```

### `response_map` requirements

- Each key is an HTTP status code: a number, or a member of `clientele.api.codes`.
- Each value is a Pydantic model, a TypedDict or a union of models. Use `None` for a status code without a body, e.g. `{204: None, 403: ErrorResponse}`.
- The annotation of `result` is a union of all the types in the map, with `None` if the map has it.
- A status code that is not in the map raises `APIException`. This includes 2xx status codes, so put the success response in the map too.

#### One type for many status codes

More than one status code can have the same type:

```python
class CreateUserRequest(BaseModel):
    name: str

class ValidationError(BaseModel):
    detail: list[dict]

@client.post(
    "/users",
    response_map={
        201: User,
        400: ValidationError,
        422: ValidationError,
    }
)
def create_user(
    result: User | ValidationError, data: CreateUserRequest
) -> User | ValidationError:
    return result

# Handle different responses
response = create_user(data=CreateUserRequest(name=""))
match response:
    case User():
        print(f"Created user {response.id}")
    case ValidationError():
        print(f"Validation failed: {response.detail[0]['msg']}")
#> Validation failed: String should have at least 1 character
```

## Connection persistence

Each `APIClient` keeps one sync and one async HTTP client open, so calls to the same server can use the same connection. Close them with `client.close()` or `await client.aclose()`.
