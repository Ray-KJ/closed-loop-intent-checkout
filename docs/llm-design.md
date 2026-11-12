# LLM design

Owner: Huang Kuan-Hsin. For configuration, startup and check commands, see the
[LLM README](../llm/README.md). This document describes the implemented service;
[contracts](contracts.md) remain authoritative for shared request/response shapes.

## Role and architecture

The LLM service interprets language and proposes actions. Core executes actions
and controls payment. Groq supplies model inference; the configured default model
is `qwen/qwen3.8-27b`. Strict JSON Schema guides generation, and Pydantic validates
the response again before it is returned to Core.

```mermaid
flowchart LR
  UI[React frontend] -->|HTTP and SSE| Core[Core API and run loop]
  Core -->|parse / collect / agent step / judge| LLM[Independent FastAPI LLM service]
  LLM -->|structured completions| Groq[Groq API]
  Core --> DB[(Catalog and ledger)]
```

The frontend chat route is Core's `/intents/collect`, not a separate LLM
`/intents/collect` endpoint. Core adds current catalog options and calls LLM
`/parse` with `mode: "collect"`. The LLM service stores no conversation or catalog,
never calls Core and has no database, Core or wallet credentials. Its Groq key is
provider-only configuration. Core's production HTTP agent adapter is implemented;
`ScriptedAgent` is a test double, never an outage fallback.

| LLM endpoint | Input and output summary |
|---|---|
| `POST /parse` | Request text plus optional current draft → complete slots, budget and reply |
| `POST /parse`, collect mode | Text, current chat draft, confirmations and Core catalog options → draft, missing fields, dialogue status and reply |
| `POST /agent/step` | Signed requirements, allowed sellers and history → one search or pick proposal |
| `POST /judge` | One product's listing text and soft conditions → a result and evidence for each condition |

For example, a cotton listing with no care information can support **cotton**
with a quote, while **machine washable** returns `exception` with null evidence.
The judge does not turn that unknown into a failure or a pass. See the
[collection request/response example](frontend-collection-integration.md#conversation-boundary)
and [agent search/pick examples](llm-agent-integration.md#protocol) for concrete JSON.

The UI edits one product slot. The formal service schema accepts 1–3 slots, so
protocol support should not be confused with a multi-product frontend. Each slot
has one size or Any; multi-size C35 and reviewed-draft creation remain deferred.
An explicit agent stop action (C41) is also not enabled.

## Implementation map

| Module (under `llm/src/llm_service/`) | Responsibility |
|---|---|
| `app.py`, `schemas.py` | HTTP routes, strict DTOs and safe failure responses |
| `provider.py`, `settings.py` | Groq transport, structured completions, configuration and bounded retries |
| `parser.py`, `collection.py` | Stateless extraction and multi-turn collection |
| `collection_followup.py`, `collection_budget.py`, `collection_reply.py` | Preserve context, resolve budget follow-ups and check reply/readiness consistency |
| `extraction.py`, `soft_requirements.py`, `size_requirements.py`, `color_groups.py` | Shared extraction, independent soft conditions, size evidence and color rules |
| `agent.py`, `agent_prompt.py`, `agent_context.py` | Search/pick proposals and compacted model context |
| `judge.py` | Listing-only soft checks, output IDs and evidence validation |

## Reliability and test boundaries

Connections allow up to 10 seconds, capped by the configured per-operation timeout
(default 12 seconds) and remaining budget. The shared scheduling budget defaults
to 45 seconds; it is not reset by retries or reply repair. HTTPX operation timeouts
are not an absolute wall-clock cancellation timer. Core's 50-second timeout and
the frontend's 60-second chat/creation deadline provide outer bounds.

Only transient 429s retry, at most twice. Valid server waits are honored in full
when there is room for another attempt; a missing `Retry-After` uses bounded
1/2-second backoff, while an invalid present header does not invent a delay.
Oversized requests/daily quotas and other failures are not retried. Context
compaction deduplicates known products and limits listing/history text sent to
the model without changing Core's recorded events. This reduces tokens but does
not remove provider quota limits.

`make llm-check` uses fake transports and validates behavior, not model accuracy.
Live synthetic checks consume Groq quota and cover only their named cases. Full
purchase/price-watch checks also need Core, browser passkeys, catalog and ledger.
Neither schema validity nor an exact quote establishes seller truthfulness,
semantic accuracy or immunity to prompt injection. No accuracy percentage or
user-study result is claimed by this document.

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
without rerunning the failed case or creating a mandate. Bounded provider 429
retries still apply inside each LLM request.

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

[`judge.py`](../llm/src/llm_service/judge.py) defines the request/result validation and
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

[`agent.py`](../llm/src/llm_service/agent.py) owns the boundary (`agent-v2`), with compact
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
first failure without rerunning the failed case; provider 429 retries still apply.
A fifth optional case tests two slots that must
choose a common seller within the combined budget:

```sh
docker compose exec -T llm uv run --frozen python -m llm_service.check_agent --case multi
```

These checks do not execute searches, create mandates, call `/judge`, move funds,
or establish general model accuracy. See the [Core wiring handoff](llm-agent-integration.md)
for adapter checks, and [the reliability handoff](llm-reliability-handoff.md)
for current behavior and pending Core coordination. Collection uses the separate
Core `/intents/collect` route and single-size DTO; C35 remains deferred.

## Collection mode (C34; single size while C35 is deferred)

Core implements `POST /intents/collect` and calls this collect mode with its catalog
options. The frontend sends a flat body and receives the bare collection result.
See [the alignment handoff](llm-core-handoff.md). Legacy `/intents/parse`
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

[`src/llm_service/color_groups.py`](../llm/src/llm_service/color_groups.py) is the source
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
limits; the CLI does not rerun failed cases, while provider 429 retries still apply.
No need to repeat already-passed cases after a 429.

Normal `make llm-check` uses fake HTTP responses and makes no model calls. The live
examples test the named cases only and do not establish general model accuracy.

## Health

`GET /health` returns liveness, provider name, configured model, whether a key is
present, and the implemented capabilities (`parse`, `judge`, `agent_step`). It
never calls Groq: configured does not mean the key is valid or quota is available.
`make smoke` checks malformed LLM inputs without making provider requests.

Core owns search execution, the 12-step loop, rejection logging, hard checks,
quote guarding, fresh price/stock checks, hashing, approval and payment. Judge
outages create exception rows in Core; unavailable agent proposals fail the run.
See the [implemented Core adapter](llm-agent-integration.md) and
[collection alignment](llm-core-handoff.md) for the integration boundary.
