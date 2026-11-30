# API v2 schemas

The shared schemas, parameters and authentication of the REST API at `/api/v2`, generated when the site is built from [the OpenAPI contract](../brickwork/openapi-v2.yaml). The operations that use them are in the [API v2 reference](api-v2-reference.md).

## Shared schemas and authentication

```python exec="on" idprefix=""
from scripts.docs_reference import api_v2_schemas
print(api_v2_schemas())
```
