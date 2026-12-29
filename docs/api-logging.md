# Logging

Set a `logger` in the config to log each request and response at the debug level.

<div data-run-examples hidden></div>

## Example

```python
import logging

from clientele import api
from pydantic import BaseModel

logging.basicConfig(level=logging.DEBUG)

config = api.BaseConfig(base_url="https://api.clientele.dev", logger=logging.getLogger("my_bookshop"))

client = api.APIClient(config=config)


class InputData(BaseModel):
    name: str


@client.post("/anything")
def send_post_data(result: dict, data: InputData) -> dict:
    return result["json"]


print(send_post_data(data=InputData(name="hello!")))
#> {'name': 'hello!'}
```

- The log has the time that each request took.
- Values of headers, query parameters and JSON fields with the name of a secret (e.g. `Authorization`, `X-API-Key`, `password`) are printed as `[redacted]`. A form or a file is printed as its size.
- **Response bodies are printed in full**, and a secret with another name is not found. Don't use the logger in production if these can hold private data.

The example logs:

```text
DEBUG:my_bookshop:HTTP Request: POST /anything
DEBUG:my_bookshop:Request Query Params: {}
DEBUG:my_bookshop:Request Payload: {'name': 'hello!'}
DEBUG:my_bookshop:Request Headers: {}
DEBUG:my_bookshop:HTTP Response: POST /anything -> 200 (0.567s)
DEBUG:my_bookshop:Response Content: {
  ...,
  "json": {
    "name": "hello!"
  }, 
}
DEBUG:my_bookshop:Response Headers: {...}
```
