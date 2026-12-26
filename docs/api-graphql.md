# GraphQL client

`GraphQLClient` works like `APIClient`, with decorators for queries and mutations.

## Basic Query

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.github.com/graphql")

class Repository(BaseModel):
    name: str
    stargazerCount: int

class RepositoryQueryData(BaseModel):
    repository: Repository

class RepositoryQueryResponse(BaseModel):
    data: RepositoryQueryData

@client.query("""
    query($owner: String!, $name: String!) {
        repository(owner: $owner, name: $name) {
            name
            stargazerCount
        }
    }
""")
def get_repo(result: RepositoryQueryResponse, owner: str, name: str) -> Repository:
    return result.data.repository

repo = get_repo(owner="phalt", name="clientele")
print(repo.name)  # "clientele"
print(repo.stargazerCount)  # 100
```

How it works:

- The arguments of the function become GraphQL variables.
- The response is validated against the type of `result`.
- GraphQL puts all results in `{"data": {...}}`, so your models need the same structure.

## Basic Mutation

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.github.com/graphql")

class Issue(BaseModel):
    id: str
    title: str

class CreateIssueData(BaseModel):
    issue: Issue

class CreateIssueMutationData(BaseModel):
    createIssue: CreateIssueData

class CreateIssueMutationResponse(BaseModel):
    data: CreateIssueMutationData

@client.mutation("""
    mutation($title: String!, $body: String!) {
        createIssue(input: {title: $title, body: $body}) {
            issue {
                id
                title
            }
        }
    }
""")
def create_issue(result: CreateIssueMutationResponse, title: str, body: str) -> Issue:
    return result.data.createIssue.issue

issue = create_issue(title="Bug report", body="Something is broken")
print(issue.id)  # "123"
print(issue.title)  # "Bug report"
```

## Optional Parameters

For an optional variable, use `| None = None`. A variable with the value `None` is left out of the request. It is not sent as `null`.

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.github.com/graphql")

class Repository(BaseModel):
    name: str
    language: str | None = None

class RepositoriesQueryData(BaseModel):
    repositories: list[Repository]

class RepositoriesQueryResponse(BaseModel):
    data: RepositoriesQueryData

@client.query("""
    query($owner: String!, $language: String) {
        repositories(owner: $owner, language: $language) {
            name
            language
        }
    }
""")
def search_repos(result: RepositoriesQueryResponse, owner: str, language: str | None = None) -> list[Repository]:
    return result.data.repositories

# Call without optional parameter - language is omitted from variables
repos = search_repos(owner="phalt")

# Call with optional parameter - language is included
python_repos = search_repos(owner="phalt", language="Python")
```

## Async Support

Use `async def` for queries and mutations:

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.github.com/graphql")

class Repository(BaseModel):
    name: str
    stargazerCount: int

class RepositoryQueryData(BaseModel):
    repository: Repository

class RepositoryQueryResponse(BaseModel):
    data: RepositoryQueryData

@client.query("""
    query($owner: String!, $name: String!) {
        repository(owner: $owner, name: $name) {
            name
            stargazerCount
        }
    }
""")
async def get_repo(result: RepositoryQueryResponse, owner: str, name: str) -> Repository:
    return result.data.repository

# Use with await
repo = await get_repo(owner="phalt", name="clientele")
```

### Async Mutations

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.github.com/graphql")

class Issue(BaseModel):
    id: str
    title: str

class CreateIssueData(BaseModel):
    issue: Issue

class CreateIssueMutationData(BaseModel):
    createIssue: CreateIssueData

class CreateIssueMutationResponse(BaseModel):
    data: CreateIssueMutationData

@client.mutation("""
    mutation($title: String!, $body: String) {
        createIssue(input: {title: $title, body: $body}) {
            issue {
                id
                title
            }
        }
    }
""")
async def create_issue(result: CreateIssueMutationResponse, title: str, body: str | None) -> Issue:
    return result.data.createIssue.issue

# Use with await
issue = await create_issue(title="Bug report", body=None)
```

## Inspecting the Response

Declare a `response` parameter after `result` to get the HTTP response:

```python
from pydantic import BaseModel
from clientele.graphql import GraphQLClient
from clientele.http import Response

client = GraphQLClient(base_url="https://api.github.com/graphql")

class Repository(BaseModel):
    name: str

class RepositoryQueryData(BaseModel):
    repository: Repository

class RepositoryQueryResponse(BaseModel):
    data: RepositoryQueryData

@client.query("""
    query($owner: String!, $name: String!) {
        repository(owner: $owner, name: $name) {
            name
        }
    }
""")
def get_repo(result: RepositoryQueryResponse, response: Response, owner: str, name: str) -> Repository:
    print(f"Status: {response.status_code}")
    print(f"Headers: {response.headers}")
    return result.data.repository

repo = get_repo(owner="phalt", name="clientele")
```

## Working with Raw Dicts

Use `result: dict` to get the JSON without validation:

```python
from clientele.graphql import GraphQLClient

client = GraphQLClient(base_url="https://api.github.com/graphql")

@client.query("""
    query($owner: String!, $name: String!) {
        repository(owner: $owner, name: $name) {
            name
            stargazerCount
        }
    }
""")
def get_repo(result: dict, owner: str, name: str) -> dict:
    return result["data"]["repository"]

repo = get_repo(owner="phalt", name="clientele")
print(repo["name"])  # "clientele"
print(repo["stargazerCount"])  # 100
```

## Configuration

`GraphQLClient` has the same [options](api-configuration.md) as `APIClient`:

```python
from clientele.graphql import GraphQLClient
from clientele.api import BaseConfig

config = BaseConfig(
    base_url="https://api.github.com/graphql",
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
