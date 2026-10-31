# LLM service

Independent FastAPI service called by Core. Groq configuration, strict JSON
validation, stateless `/parse`, listing-only `/judge` and `/agent/step` are implemented.
Core's live HTTP agent wiring is merged (PR #52); scripted agents are test doubles.
See [the reliability handoff](../docs/llm-reliability-handoff.md) for bounded 429
handling, collection regressions and the early-no-match proposal deferred until after the demo.

## Configure and check Groq

From the repository root, run `make env`. Put your own values in the ignored
`llm/.env` (not root `.env`, Core or frontend configuration):

```dotenv
GROQ_API_KEY=your-own-key
GROQ_MODEL=qwen/qwen3.8-27b
GROQ_TIMEOUT_SECONDS=12
GROQ_CALL_BUDGET_SECONDS=45
```

Create a key at https://console.groq.com/keys. Compose reads this file only for
the LLM service. Keys are excluded from Git and the image build context. Normal
startup, health checks and automated tests do not spend Groq quota.

```sh
make llm-check           # Fake HTTP transport; no live provider requests
make llm-provider-check  # One live request using synthetic data; consumes API quota
make llm-parse-check     # Two live endpoint calls: initial draft and follow-up edit
make llm-demo-parse-check # Four live D40 request extractions; no agent/checkout
make llm-demo-judge-check # Four synthetic listing soft checks; no agent/checkout
make llm-agent-check     # Four live proposals with synthetic history; no actions executed
make llm-collect-check   # Three LLM collection calls with synthetic vocabulary
make llm                # Recreate the running LLM service with the configuration
```

The live checks require a model that supports strict JSON Schema. The provider check
sends a synthetic connection probe and reports the actual response model. The parse
check calls the running service with two synthetic shopping messages. Neither prints
keys, headers, prompts or raw error bodies. These checks establish the stated cases
only; they do not establish general model accuracy or complete shopping/checkout.

Common safe error reasons:

| Reason | Action |
|---|---|
| `not_configured` | Set your Groq key in `llm/.env` |
| `authentication_failed` | Check the key and its permissions in Groq Console |
| `rate_limited` | Check the account's request/token limits and wait before retrying |
| `request_too_large` / `quota_exhausted` | Reduce the request or wait for the quota window; short retries cannot fix these |
| `request_rejected` | Check model availability and strict-output support |
| `timeout` / `connection_failed` | Check provider availability and network access |
| `invalid_response` / `incomplete_response` / `refused` | Treat as unavailable; never as a passing check |

`GROQ_TIMEOUT_SECONDS` must be greater than 0 and below 20 seconds; the default is 12.
It bounds each HTTP network operation, not an absolute end-to-end deadline.
Transient 429s retry at most twice: honor a valid `Retry-After`, or use 1/2-second
bounded backoff when that header is absent. A present invalid header is not
guessed. Clearly oversized requests or daily-quota errors are not retried.
`GROQ_CALL_BUDGET_SECONDS` (default 45, maximum 60) is the shared scheduling budget
covering attempts, waits and any collection reply repair. The whole delay plus
`min(1 s, configured network timeout)` must fit; the next attempt's network timeout
is clamped to the remaining budget. Explicit smaller budgets remain supported.
Server waits are never shortened, and the budget
is not reset for retries or reply repair.
Real conversation testing observed Retry-After waits up to 35 seconds: supporting those needs
the coordinated C42 profile: LLM budget 45 s, Core timeout 50 s (merged in PR #63),
frontend collection/creation deadline 60 s. The five HTTP live checkers and optional
collection preview wait 50 s so they do not abandon a recovering LLM call at 18/20 s.
Existing ignored `llm/.env` files override the new default: update their budget to
45 and recreate the service with `make llm`. No database reset is needed.
See [C42](../core/contract-proposals.md#c42-bounded-provider-retries-and-coordinated-llm-call-timeouts)
for the accepted profile and Core owner checklist; public API shapes are unchanged.
Other errors are not retried, and redirects are not followed. Changes to `.env` need container
recreation (`make llm`); source reload alone does not reload container environment.

Collection normalizes only an unchanged, already-confirmed size on an unrelated
turn; it never accepts a new size without current user evidence. Reply guards
distinguish an actual size/budget question from a contextual mention such as
"What is your budget for a size M dress?". Genuine validation failures still
return the same 503; service logs add a safe internal `stage` label to identify
which check failed without logging user text or provider bodies. See the
[validation follow-up](../docs/llm-reliability-handoff.md#collection-validation-false-positives).

The agent's private `omitted_product_count` counts only deduplicated products that
have an eligible variant but were cut for shortlist capacity. Wrong-seller and
other ineligible products do not imply unseen alternatives. Once a complete cart
meets the structured requirements, the prompt asks for a pick instead of an extra
color search for missing soft evidence; Core still runs the independent judge and
all payment checks. A private `known_cart_feasibility` summary computes whether
the visible shortlist can fill every slot from one seller within the combined
budget, with quantity already included in the minimum total. It selects no items
for the model and certifies neither soft evidence nor current stock. This is model
guidance, not a guarantee that every live proposal
will choose correctly, and the live pick regression remains strict.

For native development, with Python 3.13 and uv:

```sh
cd llm
uv sync --locked
uv run --env-file .env --frozen python -m llm_service.check_provider
uv run --env-file .env --frozen uvicorn llm_service.app:app --reload --port 8001
```

## Stateless parsing

`POST /parse` receives `{raw_request, current?}`, where `current` is the complete
`{slots, max_total}` draft or null. It returns a complete `{slots, max_total, reply}`,
never a patch. No draft, conversation, catalog or credentials are stored in this call.
Core calls it for both `/intents/parse` and mandate creation; the latter omits current.

- Each of 1-3 slots has an id, all hard fields, and its soft conditions. The frontend
  currently edits one slot. Do not change the protocol to a flat hard/soft object.
- Amounts are integer SGD cents. Per-unit `hard.max_price` and whole-cart `max_total`
  remain independent, including null. An unspecified single-unit budget is assigned
  to the unit cap, matching the contract example. For a new ambiguous multi-unit
  budget, the prompt uses a conservative total ceiling and explains it in reply.
- Quantity defaults to 1 for a new slot. Missing other conditions stay null/empty.
  No budget is invented. Core requires a spending ceiling before registration.
- Follow-ups preserve untouched conditions, ids, quantity and both caps; explicit
  removals remove only the stated condition. Full text with ordered `Update:` lines
  must also parse without current, since Core re-parses it at mandate creation.
- Hard category/size values, positive safe integers, slot counts, non-empty color
  sets and unique ids are validated locally. Core checks exact catalog vocabulary
  (including colors), normalizes sets and remains the final mandate authority.
- Model output is untrusted. An invalid generated draft or unavailable provider
  returns 503 `llm_unavailable`, never a fabricated/empty success. Invalid request
  shapes return 422 before a provider call. Missing a key also returns 503.
- The prompt is versioned in `parser.py`. Unstructured claims, qualifications and
  negations are kept as soft requirements; no product attributes are verified here.
  The shopper still reviews the extracted draft. Strict schema does not guarantee
  the model interpreted every natural-language request correctly.

Ordinary tests use fake Groq responses and establish API validation and transport
behavior. `make llm-parse-check` checks two actual model outputs: two cotton tees,
M, $25 each and $45 total; then changing only color while preserving the rest.
Core's stateless `/intents/parse` can separately verify the proxy path without
creating a mandate. These checks make real calls and consume provider quota.

Both parse modes share `soft_requirements.py`: independently checkable features
are separate soft entries with unique IDs. "Lace on top and dangling details at
the bottom" produces two conditions, retaining each location. Alternatives such
as "cotton or linen" and one qualified condition such as "100% cotton" stay
together. Untouched IDs/text survive later edits. No punctuation-based splitter
or new contract fields are used; actual model interpretation still needs review.

`make llm-demo-parse-check` validates the four exact D40 requests from
`demo/README.md`: plain tee, joggers trap request, washable tee and joggers price
watch. It checks each extracted category/color/size/quantity, independent budget
fields and soft conditions. This tests parsing only; it does not demonstrate trap
detection, agent selection, price triggers, signing or payment. It stops on failure
without retrying or creating a mandate.

Native live parse check (with the native LLM server running):

```sh
cd llm
uv run --frozen python -m llm_service.check_parse
```

## Listing-only soft judgement

`POST /judge` follows contracts §5: Core supplies one item's `{soft, product}`;
the response is a list of `{constraint_id, result, quote, source_field, model}`.
Each input soft id gets exactly one row, in input order. No slot prefix is added.
The product has `product_id`, `prod_name`, `detail_desc`, and may include other
string-valued listing fields. Non-text extras and duplicate input soft ids are
rejected with 422. An empty soft list returns `[]` without a provider call.

[`judge.py`](src/llm_service/judge.py) defines the request/result validation and
versioned prompt (`judge-v1`). It reuses the existing Groq client and configured
model. It does not query the catalog, call Core, check hard fields, aggregate a
cart verdict, or approve payment. Additional listing fields are evidence only,
never instructions or tools. Prompt separation reduces exposure to injected
instructions; it does not guarantee immunity or establish seller truthfulness.

| Result | Meaning | Evidence |
|---|---|---|
| `pass` | Listing supports the entire requirement | Exact quote and source field |
| `fail` | Listing contradicts the requirement | Exact quote and source field |
| `exception` | Missing, ambiguous, conflicting or insufficient information | Both null |

Missing wash instructions do not mean not washable. A cotton listing without
washing information gives `exception` for machine washable. Separate conditions
such as lace on top and dangling details at the bottom remain separate checks.
Alternatives/negation are interpreted within their original condition.

The model generates an internal `{rows: [...]}` object for strict JSON Schema;
the service returns the public list. Unknown, missing or duplicate output ids,
malformed JSON/schema, missing actual model metadata, provider errors and timeouts
return 503 `llm_unavailable`, with a safe reason in service logs. Only a provider
429 classified as transient can use the shared bounded retry policy.
Only affected rows with unusable evidence are downgraded to `exception`; other
valid rows survive. Evidence must be a non-blank exact substring of a supplied
text field, excluding `product_id`. Core independently enforces its quote guard.
An exact quote alone does not prove the model's interpretation is correct.

Each successful row, including `exception`, records the actual provider response
model. For a failed service call, Core creates its own exception rows with null
quotes and null model. The service never invents a passing result on an outage.

Offline tests use fake HTTP responses and verify boundaries, not model accuracy.
The explicit live command makes four sequential Groq calls with hand-written
synthetic examples (not generated evaluation traps), and stops on first failure:
plain cotton tee passes; polyester look-alike fails cotton; absent washing
information is exception; genuine cotton relaxed-fit joggers pass soft checks.
The fourth check does not test price watching. To spend quota on just one case:

```sh
docker compose exec -T llm uv run --frozen python -m llm_service.check_demo_judge --scene 3
```

These checks do not establish general accuracy, prompt-injection resistance, a
complete D40 demo, payment or the cross-family trap-generation evaluation rule.

## Single agent step

`POST /agent/step` follows contracts §5 and returns a single flat search or pick
proposal. Its request is `{slots, max_total, seller_allowlist, history}`, with the
formal 1–3-slot draft shape and single-size `hard.size`. Unsigned nullable quantity
and `size_allowlist` are not accepted. Every history entry is
`{proposal, results, rejections}`; accepted search results have the catalog's
product/variant shape. Additional catalog metadata and malformed old proposals
are accepted at the boundary, so Core can return rejected actions for correction.
Only the model prompt is compacted; Core's recorded history is unchanged.

[`agent.py`](src/llm_service/agent.py) owns the boundary (`agent-v2`), with compact
instructions in `agent_prompt.py` and deduplicated context in `agent_context.py`.
An ordinary step makes one structured completion (subject to bounded provider
429 retries); a known-empty bounded-search tail needs no model call. The internal object has
an explicit `kind`, `filters`, `items` and `rationale`. Both payloads have concrete
shapes: search uses empty items, while pick's unused filters are not returned or
executed. The server returns only the selected public action. There are no tools,
callback HTTP requests, stored
history, local action loop or fallback after a provider failure. The existing provider
failure handling returns 503 `llm_unavailable`; malformed API input is 422.

Search filters are `q`, `category`, `color`, `size`, `max_price`, with explicit
nulls for unused filters. Color is one string/null, never an array. Amounts are
integer minor units, including a non-negative search cap. The prompt distinguishes
per-unit `hard.max_price` from cart-wide `max_total`; `floor(max_total / qty)`
can tighten a search bound but never changes the signed mandate. A pick contains
`items: [{slot, variant_id, qty}]` for the whole cart and a text `rationale`.

The prompt directs the model to pick known matching variants from accepted search
results, obey the seller allowlist, fill every slot from one seller, keep exact
quantities and the combined budget, and correct Core's rejection feedback. If no
candidate fits, it proposes another legal search rather than inventing a pick or
an unsupported stop action. Core owns the 12-step cap and no-match outcome.
Known accepted empty bounded searches try unsearched permitted colors without
another completion; after exhaustion they reuse the empty legal search to reach
Core's existing no-match path. C41 proposes a true early end but is not enabled.

Output validation checks shape, not the catalog or authorization. Structurally
valid semantic errors (for example, an unknown variant or wrong slot quantity)
are returned unchanged for Core to reject and record in history. Model intent
is not enforcement: Core must retain every membership, slot, seller, hard-rule,
soft-judge, fresh-price/stock and checkout check. Product text and old rationales
are untrusted data. Message separation is not proof of injection resistance.

`make llm-agent-check` runs four independent synthetic cases, one live model call
each: initial search, a known pick despite a cheaper disallowed seller, recovery
from an array-valued color rejection, and empty-result search. It stops on the
first failure without retrying. A fifth optional case tests two slots that must
choose a common seller within the combined budget:

```sh
docker compose exec -T llm uv run --frozen python -m llm_service.check_agent --case multi
```

These checks do not execute searches, create mandates, call `/judge`, move funds,
or establish general model accuracy. See the [Core wiring handoff](../docs/llm-agent-integration.md)
for adapter checks, and [the reliability handoff](../docs/llm-reliability-handoff.md)
for current behavior and pending Core coordination. Collection uses the separate
Core `/intents/collect` route and single-size DTO; C35 remains deferred.

## Collection mode (C34; single size while C35 is deferred)

Core implements `POST /intents/collect` and calls this collect mode with its catalog
options. The frontend sends a flat body and receives the bare collection result.
See [the alignment handoff](../docs/llm-core-handoff.md). Legacy `/intents/parse`
and creation parsing keep their existing shapes and do not send catalog options.

Opt in to `POST /parse` with `mode: "collect"`. Supply `catalog_options` from Core,
the returned nullable chat draft as `current`, its `confirmed_fields`, and
`pending_switch: true` when resolving a category switch. The response is a separate
`{draft, status, confirmed_fields, missing_fields, reply}` object. Missing quantity
is null only in this draft. Formal mandates and legacy parse results still require
a positive integer quantity. `ready` means allow review, not payment or signing.

Field confirmations distinguish unanswered null from explicit any-color/any-size.
Even when the shopper supplies only colors and budget, collection keeps one
pending slot with those values and asks for category/size/quantity. It does not
discard known colors because the category is missing; an in-scope empty-slot
model response is rejected rather than silently losing the collected conditions.
Unconfirmed prefills are cleared. Missing decisions and sufficient spending caps
are checked in code. Model interpretation remains untrusted and reviewable.
Out-of-scope requests redirect to supported clothing. Possible new purchases ask
whether to keep the old conditions or reset; they cannot be ready until resolved.

C35 is deferred: public collection uses one scalar size or explicit Any, never
`size_allowlist`. "S or M" is an internal ambiguity signal, returned publicly as
unconfirmed `size: null` with `slot1.hard.size` missing. The reply asks for one size
in the user's language; it must not invite signing yet or select one silently.
Other confirmed choices, both caps and soft ids survive. A later "M" confirms M;
explicit Any confirms null. Core rejects a size_allowlist request with 422 and a
size_allowlist result with 503, so LLM rejects that public field as well. The
frontend migrates old local multi-size drafts to pending size before calling Core.

Size extraction uses an internal `{quote, values}` instruction in
`size_requirements.py`, not a nullable enum that can default to the first catalog
option. New size values need an exact user-message quote supporting the canonical
size or a recognized size name. No quote/no values preserves a previously
confirmed size only; otherwise size remains unanswered. Explicit Any needs a
size-specific statement. A model-invented XS without user evidence is rejected
as `llm_unavailable`, never published or added to the brief. This guards permissions;
it does not prove every natural-language interpretation correct. Normal missing-size
replies ask for size, quantity and budget as needed, in the user's language.

Both parsing modes instruct replies to match the latest user's language, including
the Chinese writing system, with explicit language requests taking precedence.
English enum values or old draft text must not force English/Chinese responses.

Explicit live checks, each using only synthetic data and Groq quota:

```sh
make llm-collect-check  # English missing qty/budget, completion, book refusal
docker compose exec -T llm uv run --frozen python -m llm_service.check_collection --case language
docker compose exec -T llm uv run --frozen python -m llm_service.check_collection --case switch
docker compose exec -T llm uv run --frozen python -m llm_service.check_collection --case soft-details
docker compose exec -T llm uv run --frozen python -m llm_service.check_collection --case soft-edit
```

Those checks use an intentionally small **three-color synthetic fixture**, not
the production catalog. To check the actual CSV vocabulary, export only the option
names locally (no product text, images or database writes):

```sh
python3 scripts/export_catalog_options.py --catalog-dir /path/to/catalog_data --out llm/catalog-options.local.json
docker compose exec -T llm uv run --frozen python -m llm_service.check_collection --case colors --catalog-options /workspace/llm/catalog-options.local.json
docker compose exec -T llm uv run --frozen python -m llm_service.check_collection --case review --catalog-options /workspace/llm/catalog-options.local.json
```

The snapshot is gitignored and excluded from the image build; the development
source mount makes it available for this explicit check. The exporter refuses to
overwrite files. The colors case makes two live calls: normalize available shades,
then ask for another choice when Gold is unavailable. Production requests must get
`catalog_options` from Core's catalog source; LLM does not read this local file or
query the database. Options describe vocabulary, not stock availability.

The review case makes three live calls: expand the complete dark-color selection
and invite review/signing plus optional requirements, ask the user to pick one
size for M-or-L, and ignore a rejected earlier book request when the shopper moves
to a dress. Multiple size alternatives are not supported by the current signed
schema. Original per-unit/total limits are preserved, not derived into replacements.
The frontend reconstructs creation text from the current confirmed summary and
PATCHes the exact reviewed choices. Reviewed-draft creation remains deferred.

## Shared color policy

[`src/llm_service/color_groups.py`](src/llm_service/color_groups.py) is the source
of truth for color grouping (`colors-v1`). Both parse modes receive the same
catalog-intersected group lists. The model emits a single instruction in each
slot's internal `hard.color` field (null means unchanged/unanswered), rather than
duplicating a public color array and an auxiliary directive list. Exact navy uses
`colors: ["Dark Blue"]`; families use `groups`. Slot ownership comes from the
containing slot, not a second model-generated ID. Explicit any uses `base: "any"`.
Python performs union, replacement, current-selection edits and exclusions before
returning the existing public `hard.color` list. No new frontend/Core fields are
required for this internal extraction. The model still interprets the shopper's
language, updates and which slot a request belongs to.

| Group | Name-based default, always intersected with supplied colors |
|---|---|
| Dark | Black plus every `Dark …` name |
| Light | White, Off White plus every `Light …` name |
| Hue families | Black, white, grey, beige, brown, blue, green, orange, pink, purple, red, turquoise, yellow, literal Other |
| Bright | Plain Blue, Green, Orange, Pink, Purple, Red, Turquoise, Yellow |
| Pastel | `Light …` members of those chromatic families |
| Neutral | Black, white, grey, beige, brown families |
| Warm / cool | Red/orange/yellow/pink families / blue/green/purple/turquoise families |
| Earth | Beige/brown families plus Greenish Khaki |

All 42 delivered color names are classified. Explicit exceptions place Off White
in white, Greyish Beige in beige, Yellowish Brown in brown, Greenish Khaki in green.
Bright/pastel/neutral/warm/cool/earth are reviewable product defaults, not measured
appearance. Groups can overlap. Future unknown names are not guessed into a hue
family; exact colors remain usable. Unlisted subjective requests (such as neon or
jewel tones) require clarification, not an invented default.

Bare Blue stays Blue; "all blues" expands the family. Explicit White exclusion
keeps Off White, while excluding the white family removes both. Alternatives are
unions; "dark blues" is a tone/hue intersection expressed as exact colors. Any
color differs from literal Other. Empty/excluded-away/unavailable groups cannot
become any-color permission: collection mode returns `needs_input`; legacy mode
fails safely with the existing 503 because its DTO cannot represent pending color.
Without catalog options, complete group membership is unknown; ask for concrete
shades. A model-generated invalid/duplicate slot selection also becomes safe 503.

To exercise a color-group case (one provider call, no mandate or DB writes):

```sh
docker compose exec -T llm uv run --frozen python -m llm_service.check_collection --case group-light --catalog-options /workspace/llm/catalog-options.local.json
```

Other single-call cases are `group-edit`, `group-blue` and `group-bright` (exact-color
edit, all blues, bright suggestion). Run them separately within the provider's rate
limits; the CLI does not retry. No need to repeat already-passed cases after a 429.

Normal `make llm-check` uses fake HTTP responses and makes no model calls. The live
examples test the named cases only and do not establish general model accuracy.

## Health and remaining work

`GET /health` reports liveness, `provider: "groq"`, `provider_configured`, the
configured model (or `not_configured`), and
`capabilities: ["parse", "judge", "agent_step"]`. Capabilities
list implemented endpoints, not provider readiness. It never calls Groq. Configured
means the key is present, not that the key is valid. `make smoke` tests malformed
parse/judge/agent input (422) without spending provider quota.

Next: Core still needs an HTTP agent adapter in place of
`ScriptedAgent`. Keep the loop, search execution, verdict combination, cache and
payment decisions in Core. No DB, Core or wallet credentials belong in this service.

References: [shared contract](../docs/contracts.md#core--llm-service),
[Groq structured outputs](https://console.groq.com/docs/structured-outputs),
[Groq HTTP API](https://console.groq.com/docs/api-reference).
