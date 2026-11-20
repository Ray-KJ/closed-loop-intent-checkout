# Relay LLM service

An independent FastAPI service that uses **Groq** to interpret shopping requests,
propose an agent action and judge listing evidence. Groq is the inference provider;
`GROQ_MODEL` selects the model. Core's live HTTP integration is implemented.
The LLM service has no database or payment credentials and never calls Core.

## Implemented features

| Endpoint | Purpose | Who calls it |
|---|---|---|
| `POST /parse` | Turn a request or edit into structured requirements | Core parsing and mandate creation |
| `POST /parse` with `mode: "collect"` | Collect missing decisions over several turns and return a reviewable draft | Core's `POST /intents/collect` |
| `POST /agent/step` | Return one `search` or `pick` proposal using the supplied history | Core's agent run loop |
| `POST /judge` | Check soft requirements against listing text, with quotes for pass/fail | Core's cart check |
| `GET /health` | Report liveness and provider configuration without calling Groq | Service health checks |

Collection asks for missing choices, preserves confirmed conditions, separates
independent soft requirements and responds in the user's language. The judge
returns `pass`, `fail` or `exception` (cannot tell). Core executes searches and
retains all authorization, hard-rule, quote, stock, price and payment checks.

## Configure and start

From the repository root, run `make env`, then set your own values in the ignored
`llm/.env` file:

```dotenv
GROQ_API_KEY=your-own-key
GROQ_MODEL=qwen/qwen3.8-27b
GROQ_TIMEOUT_SECONDS=12
GROQ_CALL_BUDGET_SECONDS=45
```

Create a key at https://console.groq.com/keys. It belongs only in the LLM service,
never frontend/Core configuration or Git. Then run:

```sh
make llm
```

Use `make up` for the whole stack; the repository's [first-run guide](../README.md#requirements-and-first-run)
also covers database migrations and catalog/demo funding. Recreate the LLM service
with `make llm` after `.env` changes. Startup and health checks do not call Groq.

For native development with Python 3.13 and uv:

```sh
cd llm
uv sync --locked
uv run --env-file .env --frozen uvicorn llm_service.app:app --reload --port 8001
```

## Check

| Command (repository root) | What it checks |
|---|---|
| `make llm-check` | Lint and offline tests using fake HTTP responses; no Groq quota |
| `make llm-provider-check` | One live synthetic provider request |
| `make llm-parse-check` | Initial parsing and a follow-up edit |
| `make llm-demo-parse-check` | Four parsing fixtures, including the historical scenario 2 |
| `make llm-demo-judge-check` | Four synthetic listing checks; no agent or checkout |
| `make llm-agent-check` | Four synthetic search/pick proposal cases; no actions executed |
| `make llm-collect-check` | Multi-turn collection and an unsupported-product request |

The live commands consume Groq quota and require a running/configured service
where applicable. They test named examples, not general model accuracy. See the
[design document](../docs/llm-design.md) for single-case commands and DTO examples.
The showcase uses scenarios 1, 4, 3; older four-case parsing/judging checks remain
useful regression fixtures.

## Timeouts and failures

- Connection establishment: up to **10 seconds**, capped by the configured network
  timeout and remaining scheduling budget.
- `GROQ_TIMEOUT_SECONDS`: **12 seconds** by default for each network operation,
  such as waiting for response data; it is not the total request deadline.
- `GROQ_CALL_BUDGET_SECONDS`: **45 seconds** shared by attempts, rate-limit waits
  and any reply repair. Core waits 50 seconds; frontend chat/creation waits 60.
- Transient 429s retry at most twice. A valid `Retry-After` is honored in full if
  it fits; a missing header uses bounded 1/2-second backoff. Daily quota and
  oversized-request errors are not retried. Groq's 400 `json_validate_failed`, when
  the model's output breaks the JSON Schema, is retried once within the same budget.
  Other errors are not retried.

| Safe error reason | What to check |
|---|---|
| `not_configured` / `authentication_failed` | Key in `llm/.env` and Groq permissions |
| `rate_limited` / `quota_exhausted` / `request_too_large` | Token/request limits, quota window or request size |
| `timeout` / `connection_failed` | Network and provider availability |
| `invalid_generation` | The model broke the JSON Schema twice in a row; usually random, so retry the request |
| `request_rejected` | Model and strict JSON Schema support |
| `invalid_response` / `incomplete_response` / `refused` / `provider_error` | Model/provider failure; never treat it as a passing check |

Malformed input returns 422. Provider/output failures return 503 `llm_unavailable`;
logs use safe reason/stage labels without provider bodies, user text or keys.
An agent failure ends the Core run without a scripted fallback. A judge outage
is handled differently: Core creates Cannot tell rows with null evidence/model.

## Design and integration details

- [LLM design](../docs/llm-design.md): architecture, parsing/collection, colors, agent steps, judgement and limitations.
- [Shared contract](../docs/contracts.md) and [collection alignment](../docs/llm-core-handoff.md).
- [Core agent integration](../docs/llm-agent-integration.md): implemented adapter and checks.
- [Reliability handoff](../docs/llm-reliability-handoff.md): retries and coordinated timeouts.
- [Groq structured outputs](https://console.groq.com/docs/structured-outputs) and [HTTP API](https://console.groq.com/docs/api-reference).
