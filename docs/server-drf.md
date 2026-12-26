# Using Clientele with Django REST Framework

Generate a Python client for a Django REST Framework (DRF) API with Clientele and drf-spectacular.

A working Django REST Framework application with the code from this guide is in [`server_examples/django_rest_framework/`](https://github.com/phalt/clientele/tree/main/server_examples/django_rest_framework).

## Prerequisites

- A Django REST Framework application
- [drf-spectacular](https://github.com/tfranzel/drf-spectacular) installed and configured

## Why drf-spectacular?

Clientele needs an OpenAPI 3 schema, and Django REST Framework does not generate one. drf-spectacular does.

## Step 1: Install and Configure drf-spectacular

If you haven't already set up drf-spectacular, follow these steps:

### Install drf-spectacular

```sh
pip install drf-spectacular
```

### Configure Django Settings

Add to your `settings.py`:

```python
INSTALLED_APPS = [
    # ...
    'rest_framework',
    'drf_spectacular',
    # ...
]

REST_FRAMEWORK = {
    # ...
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'Your API',
    'DESCRIPTION': 'Your API description',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
}
```

### Add URL Patterns

In your `urls.py`:

```python
from drf_spectacular.views import SpectacularAPIView
from django.urls import path

urlpatterns = [
    # ...
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
]
```

## Step 2: Get Your OpenAPI Schema

After configuring drf-spectacular, your OpenAPI schema is available at:

```sh
http://your-api-domain/api/schema/
```

For local development:

```sh
http://localhost:8000/api/schema/
```

### Downloading the Schema

Use the URL if you can open it from your computer:

```sh
clientele start-api -u http://localhost:8000/api/schema/ -o my_client/
```

Or download the schema first:

```sh
curl http://localhost:8000/api/schema/ > openapi.json
clientele start-api -f openapi.json -o my_client/
```

Or write the schema with the Django management command:

```sh
python manage.py spectacular --file openapi.json
clientele start-api -f openapi.json -o my_client/
```

## Step 3: Generate the client

```sh
clientele start-api -u http://localhost:8000/api/schema/ -o my_client/
```

### Async Client

If you want an async client (note: DRF itself is synchronous, but the client can be async):

```sh
clientele start-api -u http://localhost:8000/api/schema/ -o my_client/ --asyncio
```

## Step 4: Use the client

### Example

```python
from my_client import client, schemas

# List resources
response = client.list_users_api_users_get()

# Create a resource
user_data = schemas.UserRequest(
    username="alice",
    email="alice@example.com"
)
response = client.create_user_api_users_post(data=user_data)

# Handle responses
match response:
    case schemas.User():
        print(f"User created: {response.username}")
    case schemas.ValidationError():
        print(f"Validation failed: {response.detail}")
```

### Async example

```python
from my_async_client import client, schemas

async def create_user():
    user_data = schemas.UserRequest(
        username="alice",
        email="alice@example.com"
    )
    response = await client.create_user_api_users_post(data=user_data)
    return response
```

## Improving operationId in DRF

By default, drf-spectacular generates operation IDs from view names and paths. You can customize them for cleaner function names.

### Using extend_schema Decorator

```python
from drf_spectacular.utils import extend_schema
from rest_framework import viewsets

class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    
    @extend_schema(operation_id="list_users")
    def list(self, request):
        return super().list(request)
    
    @extend_schema(operation_id="create_user")
    def create(self, request):
        return super().create(request)
    
    @extend_schema(operation_id="get_user")
    def retrieve(self, request, pk=None):
        return super().retrieve(request, pk)
```

The client then has `client.list_users()`, `client.create_user()` and `client.get_user()`.

### For Function-Based Views

```python
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view

@extend_schema(
    operation_id="get_user_stats",
    responses={200: UserStatsSerializer}
)
@api_view(['GET'])
def user_stats(request, user_id):
    # ...
    return Response(data)
```

## Authentication

See [api authentication](api-authentication.md).

## Serializers and Schemas

DRF serializers become Pydantic models in the generated client:

### DRF Serializer

```python
from rest_framework import serializers

class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'is_active']
```

### Generated Pydantic Schema

```python
# In my_client/schemas.py
import pydantic

class User(pydantic.BaseModel):
    id: int
    username: str
    email: str
    is_active: bool
```

### Usage

```python
# The client returns properly typed responses
response = client.get_user_api_users_id_get(id=123)
# response is typed as schemas.User
print(response.username)
```

## Path and Query Parameters

Query parameters become function arguments:

DRF view with filters:

```python
class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.all()
    serializer_class = UserSerializer
    filterset_fields = ['is_active', 'username']
```

Client:

```python
# Query parameters become function arguments
response = client.list_users_api_users_get(
    is_active=True,
    username="alice"
)
```

## Response Models

DRF's serializers become response models in the client:

DRF viewset:

```python
from rest_framework import serializers, viewsets

class User(serializers.ModelSerializer):
    class Meta:
        model = UserModel
        fields = ['id', 'username', 'email']

class UserViewSet(viewsets.ModelViewSet):
    queryset = UserModel.objects.all()
    serializer_class = User
```

Client:

```python
response = client.get_user_api_users_id_get(id=123)
# response is typed as schemas.User
print(response.username)
```

## Keep the client up to date

Commit the generated client to git. When the API changes, run `start-api` again with `--regen` and review the diff.

## Next Steps

- [Configure authentication](api-authentication.md)
- [Set up testing](api-testing.md)
