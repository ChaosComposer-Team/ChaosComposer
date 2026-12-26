# Shared AI service

HTTP-triggered and queue-triggered Functions can call the same synchronous Python
service from their handlers. Access the service inside the handler so Azure
OpenAI configuration and credentials are only needed when a feature uses AI.

```python
from pydantic import BaseModel, ConfigDict

from ai_service import get_ai_service


class Challenge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str


ai = get_ai_service()
idea = ai.generate_text(
    "Suggest a short rhythm exercise.",
    system="Return one sentence.",
    max_output_tokens=80,
)
challenge = ai.generate_structured(
    "Suggest a secret rhythm challenge.",
    Challenge,
    max_output_tokens=120,
)
vector = ai.embed_text("A short three-beat pattern")
```

| Caller | Interface |
| --- | --- |
| Tharun | Use `generate_text` for prompts and `generate_structured` with feature-owned schemas for challenges or musical evaluation. |
| Adrian | Pass the feature's composition schema to `generate_structured` and validate the returned Pydantic model against the editor's musical constraints. |
| Ayushi | Use `embed_text` for semantic comparisons and `generate_structured` when guessing needs a machine-readable response. Handle the service's content-filter error in the moderation integration. |
| Paul | Pass game-host instructions through `system` and use a feature-owned challenge schema with `generate_structured`. |
| Earl | Call the methods directly from the queue-triggered Function and pass the invocation UUID as `correlation_id`. |

## Azure OpenAI setup

The service uses Azure OpenAI v1 Chat Completions and Embeddings. Start with
`gpt-4.1-mini` version `2025-04-14` and `text-embedding-3-small` where available.
Use Azure deployment names in the settings. Run live tests when selecting or
changing deployments. The chat deployment must accept system messages,
`max_completion_tokens`, and strict JSON Schema response formats.
[Structured outputs](https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/structured-outputs),
[Embeddings](https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/embeddings).

| Setting | Value |
| --- | --- |
| `AZURE_OPENAI_ENDPOINT` | HTTPS resource root such as `https://your-resource.openai.azure.com`. |
| `AZURE_OPENAI_CHAT_DEPLOYMENT` | Chat deployment name. |
| `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` | Embedding deployment name. |
| `AZURE_OPENAI_AUTH_MODE` | `azure_cli` locally and `managed_identity` in Azure. |
| `AZURE_OPENAI_MANAGED_IDENTITY_CLIENT_ID` | Client ID of the Function App's user-assigned runtime identity. Leave empty when using an enabled system-assigned identity. |

Grant each developer who needs live access the **Cognitive Services OpenAI User**
role on the resource and sign in with `az login`. In Azure, grant the same role
to the Function App's runtime identity. Configure Azure settings on the backend
Function App and local settings in the backend's ignored `local.settings.json`.
[Microsoft Entra authentication and role assignment](https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/managed-identity).
