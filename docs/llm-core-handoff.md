# Requirement collection alignment and remaining proposals

C34 (b)/(c) are accepted and implemented by Core: frontend chat calls
`POST /intents/collect`; Core calls LLM `/parse` in collect mode. C34 (a) is
accepted only for that collect call. C34 (d)/(f) remain draft beyond the accepted
confirmation-path format; reviewed creation (e) and multi-size C35 are deferred.
See the current status entries in `core/contract-proposals.md` and contracts §5.
This implementation follows those decisions without editing the formal contract.

## Implemented boundary

```text
Frontend POST /intents/collect
  -> Core reads catalog options
  -> LLM POST /parse {mode: collect, ...}
  -> {draft, status, confirmed_fields, missing_fields, reply}
```

The frontend body is flat `{raw_request, current, confirmed_fields, pending_switch}`.
No `collection` wrapper or feature flag is required. A 404/405 means the route is
unavailable; real validation and service errors keep their original meanings.
The browser does not call LLM and does not supply catalog eligibility.

The chat draft is `{slots, max_total}`. Each slot has `{id, hard, soft}`; hard is
`{category, color, size, qty, max_price}`. Quantity is nullable only in this unsigned
draft. Category/color/size null is unanswered unless the relevant confirmation
explicitly records Any (only color and size permit Any). Formal mandates still
require positive quantity; collect never creates, registers, signs or purchases.

Dialogue statuses are `needs_input`, `ready`, `out_of_scope`, `confirm_switch`.
They are not mandate lifecycle states. Readiness requires category/quantity,
specific or explicitly Any color/size, and sufficient spending limits. Core
checks fixed request rules; catalog-dependent missing decisions and dialogue
interpretation remain in LLM. Replies follow the latest user's language.

## Catalog vocabulary

Core supplies `catalog_options: {categories, colors, sizes}` from the same source
as `GET /catalog/options`. Only the collect call sends it; existing `/intents/parse`
and creation-time `/parse` calls send none. Do not describe the original broader
C34 vocabulary proposal as fully accepted.

Do not hardcode the delivered CSV's 42 colors in frontend or LLM. The shared
`llm_service/color_groups.py` expands families against the supplied vocabulary:
dark includes Black and Dark-prefixed names; light includes White, Off White and
Light-prefixed names. The exact selected names are shown for review. Unknown
labels remain unresolved, never substituted with a similar color or converted to
Any. Literal Other is a catalog color, not permission to buy any color.

Three-color dictionaries in tests are synthetic fixtures. The ignored local CSV
option snapshot is an explicit testing aid, never a production dependency.
Options describe vocabulary, not inventory or every purchasable combination.

## Single-size compatibility while C35 is deferred

Core refuses size_allowlist in collect requests (422) and results (503). LLM
collection and the frontend now use a single-size public DTO only.

- "S or M", "S/M" and "S 或 M 都可以" ask the shopper to choose ONE size.
- The model emits an internal size instruction with quoted user text and values.
  Two values identify ambiguity; Python returns size null and removes confirmation.
  New sizes without supporting user text are refused; catalog XS is not a default.
- Other fields, quantities, both caps, soft requirements and ids are preserved.
- Unrelated follow-ups leave size unanswered. A later "M" confirms M. An explicit
  "any size" confirms null deliberately. Mixed sizes one each are unsupported.
- Old browser drafts containing size lists or preview metadata are migrated to
  pending scalar size, with a visible re-selection prompt. No list is sent to Core.
- C35 remains a future coordinated signed-field change; this compatibility fix
  does not approve it or add multi-size matching, signing or payment support.

## Creation and remaining work

Frontend creates through `POST /intents`, then PATCHes the exact reviewed slot,
independent per-unit/total caps, allowed stores and expiry before confirmation.
Creation text contains current choices, not chat history or rejected book requests.
Core still re-parses that text; reviewed_draft creation remains deferred. Do not
claim creation re-parsing itself preserves all user confirmations. On failure,
show the error and stop; never silently sign a looser replacement.

The frontend remains one-product UI even though formal Core/LLM types support
1–3 slots. No mandate statuses, signed fields, permissions or budget semantics
change here. The per-unit input remains hidden but existing explicit caps survive.

The LLM agent endpoint and Core's production HTTP adapter/provider-error run mapping
are implemented. ScriptedAgent is a test stand-in; see
[the agent handoff](llm-agent-integration.md). Broad model accuracy and complete
D40 purchase/price-watch evaluation remain separate from these boundary checks.

## Checks

- `make llm-check`: fake-provider DTO, pending size, explicit Any, budgets, colors,
  out-of-scope, soft-constraint and existing judge/agent regression tests.
- `make frontend-check`: route/body/error mapping, scalar UI, saved-draft migration,
  readiness, creation serialization and existing lifecycle tests/build.
- The optional collection-preview adapter uses the same flat collect interface,
  with no purchase routes, DB credentials or provider key. It is not needed for
  normal Core mode. Its offline tests do not spend provider quota.
- Live Core -> LLM -> Groq collection checks must verify the reply AND draft state,
  including a follow-up choosing one size. Collect calls do not create mandates.

See [frontend details](frontend-collection-integration.md) for request examples.
