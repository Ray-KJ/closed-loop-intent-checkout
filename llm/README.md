# LLM service

Independent FastAPI service called by Core. This first increment provides Groq
configuration, a strictly validated JSON client, and an explicit connectivity check.
`/parse`, `/judge` and `/agent/step` are still unimplemented and return 501.

## Configure and check Groq

From the repository root, run `make env`. Put your own values in the ignored
`llm/.env` (not root `.env`, Core or frontend configuration):

```dotenv
GROQ_API_KEY=your-own-key
GROQ_MODEL=qwen/qwen3.8-27b
GROQ_TIMEOUT_SECONDS=12
```

Create a key at https://console.groq.com/keys. Compose reads this file only for
the LLM service. Keys are excluded from Git and the image build context. Normal
startup, health checks and automated tests do not spend Groq quota.

```sh
make llm-check           # Fake HTTP transport; no live provider requests
make llm-provider-check  # One live request using synthetic data; consumes API quota
make llm                # Recreate the running LLM service with the configuration
```

The live check requires a model that supports strict JSON Schema. It sends only a
synthetic connection probe and reports the actual response model. It prints no
key, headers, prompts or raw error body. A successful check proves this one request
worked; it does not establish judge accuracy or complete the shopping endpoints.

Common safe error reasons:

| Reason | Action |
|---|---|
| `not_configured` | Set your Groq key in `llm/.env` |
| `authentication_failed` | Check the key and its permissions in Groq Console |
| `rate_limited` | Check the account's request/token limits and wait before retrying |
| `request_rejected` | Check model availability and strict-output support |
| `timeout` / `connection_failed` | Check provider availability and network access |
| `invalid_response` / `incomplete_response` / `refused` | Treat as unavailable; never as a passing check |

`GROQ_TIMEOUT_SECONDS` must be greater than 0 and below Core's 20-second timeout.
It bounds each HTTP network operation, not an absolute end-to-end deadline. The
client does not retry or follow redirects. Changes to `.env` need container
recreation (`make llm`); source reload alone does not reload container environment.

For native development, with Python 3.13 and uv:

```sh
cd llm
uv sync --locked
uv run --env-file .env --frozen python -m llm_service.check_provider
uv run --env-file .env --frozen uvicorn llm_service.app:app --reload --port 8001
```

## Health and remaining work

`GET /health` reports liveness, `provider: "groq"`, `provider_configured`, the
configured model (or `not_configured`), and `capabilities: []`. It never calls
Groq. Configured means the key is present, not that the key is valid or a business
endpoint is ready. `make smoke` remains a provider-quota-free stack check.

Next: contract-shaped `/parse`, `/judge`, then `/agent/step`, each with endpoint
tests and live examples. Core still needs an HTTP agent adapter in place of
`ScriptedAgent`. Keep the loop, search execution, verdict combination, cache and
payment decisions in Core. No DB, Core or wallet credentials belong in this service.

References: [shared contract](../docs/contracts.md#core--llm-service),
[Groq structured outputs](https://console.groq.com/docs/structured-outputs),
[Groq HTTP API](https://console.groq.com/docs/api-reference).
