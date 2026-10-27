# Frontend requirement collection integration

Status: frontend implementation on `feat/frontend-llm`; public wrapper below is a
proposal pending Core review. The frozen contract has not been edited. Core's
current `/intents/parse` does not implement this wrapper. No frontend-to-LLM call,
provider key, mock fallback in Core mode, or additional backend route was added.

## Conversation boundary

Frontend calls `POST /intents/parse` with the usual `X-Demo-User` header:

```json
{
  "raw_request": "I want light colors, with a total budget of SGD 50.",
  "current": {
    "slots": [{
      "id": "slot1",
      "hard": {"category": null, "color": null, "size": null, "qty": null, "max_price": null},
      "soft": []
    }],
    "max_total": null
  },
  "collection": {"confirmed_fields": [], "pending_switch": false}
}
```

Core needs a separate nullable conversation DTO (not a signed mandate or existing
positive-quantity parse DTO). It obtains `catalog_options` from the same source as
`GET /catalog/options`, and calls LLM `/parse` with `mode: "collect"`, the request,
current draft, confirmed fields and pending switch. The browser does not supply
or independently hardcode catalog eligibility. The frontend owner chose Core to
supply options on every parse call, including mandate creation/re-parsing.

Return the LLM collection result in a `collection` wrapper:

```json
{
  "collection": {
    "draft": {
      "slots": [{
        "id": "slot1",
        "hard": {"category": null, "color": ["White", "Off White", "Light Blue"], "size": null, "qty": null, "max_price": null},
        "soft": []
      }],
      "max_total": 5000
    },
    "status": "needs_input",
    "confirmed_fields": ["slot1.hard.color", "max_total"],
    "missing_fields": ["slot1.hard.category", "slot1.hard.size", "slot1.hard.qty"],
    "reply": "For light colors, I suggest White, Off White and Light Blue; you can check or change this selection. What clothing category, size and quantity would you like?"
  }
}
```

These colors illustrate a test catalog, not current inventory. The adapter also
accepts an unwrapped collection result for compatibility with an agreed direct
DTO. It rejects the old `{slots, max_total, reply}` as a chat result: no quantity
1 or SGD 60 prefills become user answers. Core validation errors from the missing
wrapper produce an actionable message and leave the draft unchanged. Other Core
errors keep their actual refusal reason. Until integration, shoppers can complete
the form manually and use the existing mandate routes.

## Draft and review behavior

- Blank quantity/budgets; unanswered and explicitly any are different states.
- One product/slot. Color lists are acceptable alternatives. Chat can also collect
  accepted size alternatives as an unsigned preview; formal multi-size review is blocked.
- Manual answers update confirmation paths; every call includes the current state.
- `out_of_scope` preserves the previous supported brief; book requests/refusals stay
  in chat. `confirm_switch` blocks review and offers keep conditions/start fresh.
- Readiness is checked locally as well as at the server; a ready label alone does
  not bypass missing decisions or catalog vocabulary. Optional requirements can
  still be added after readiness.
- Saved drafts/conversations are browser-local and scoped to the chosen identity.
  Core-mode drafts survive reload without initializing demo wallets. Older saved
  defaults need reconfirmation, with quantity and budgets cleared.
- Product category/color/size are suggestions until accepted. Product prices and
  quantity are never authorization defaults. A new brief clears only the saved
  brief; authorizations, orders and wallets are untouched.
- Colors use an always-visible palette and removable named chips, with no search
  input or unanswered-state button. Swatches
  are illustrative; names and product photos remain the reference. No frontend
  color-family logic is used for production parsing. The local demo parser is a
  deliberately limited simulator, not a substitute for Groq.

## Creating and editing mandates

Frontend uses the existing `POST /intents {raw_request, mode}` followed by `PATCH`
with the exact reviewed slot, both original caps, stores and expiry. `raw_request`
is reconstructed from the current confirmed choices and optional requirements;
no transcript/Update lines or rejected requests are carried into it. Core still
must ensure creation/re-parsing preserves those decisions; its validators and
registration/signing boundary remain authoritative. Review never starts the agent.

The UI retains `hard.max_price` as its historical *total* field and stores the
wire per-unit cap as `unit_max_price`. Wire serialization sends total to
`max_total` and per-unit cap to `slots[0].hard.max_price`. Both remain independent
through chat, save, quantity edits, review and final creation. The per-unit input is hidden. Explicit per-unit limits still appear in the
purchase/signing summary and are never dropped or converted into a total limit.

Approval edits load categories/colors/sizes from Core options, and preserve
unchanged soft IDs. The local demo also enforces/signs its explicit per-unit cap;
existing demo records without the field keep their original signed shape.

## Verification

`make frontend-check` runs lint, demo-mode tests and a production build. Tests
cover partial drafts, explicit any, product suggestions, old saved drafts,
English/Chinese demo collection, book-to-dress changes, category-switch decisions,
both budgets, reload persistence, rejection of legacy/malformed chat results,
readiness controls and the existing payment/refund/shipping scenarios.

Browser checks on the current Core verify blank defaults, palette selection,
manual readiness, saving/restoring and the integration-pending error. These are
not a completed frontend/Core/Groq end-to-end test; that requires the Core work
above. Local demo responses are labeled simulated.

A live, stateless legacy Core/Groq probe exposed why the reviewed-draft handoff
still matters: a field-label-style summary returned 503, and a natural-language
request preserved category/quantity/both budgets but omitted the color alternatives.
Creation now reconstructs a natural purchase sentence, then always PATCHes the
exact reviewed structured choices before offering confirmation/signing. Do not
treat legacy re-parsing as confirmation tracking or claim complete end-to-end
collection accuracy from these checks. No mandate/order/payment was created by
the probe. Core's eventual integration should accept/retain the reviewed draft
and validate it without losing conditions to a second interpretation.

## Optional live preview adapter

`compose.collection-preview.yaml` adds `scripts/collection_preview.py` for opt-in
local UI testing. It implements only the proposed `/intents/parse` wrapper and
health; the Vite dev proxy sends only that parse route to it. It authenticates the
demo user through Core `/catalog/options` on every call, passes actual options and
collection context into LLM `/parse`, validates the result, and returns the wrapper.
It does not modify Core routes, supply a fake catalog, or initialize a mock ledger.

The adapter has no database network, host port, provider key, DB credentials or
LLM `.env` mount. Frontend preview mode blocks non-chat Core mutations and disables
review/signing; its browser-local drafts are stored separately. Other reads still
come from Core. Startup/restore commands are in the frontend README. Normal Compose
configuration remains unchanged. Provider errors remain errors, with no retries or
simulated fallback. This adapter is removable after Core adopts the wrapper.

Live UI testing also exposed a redundant-metadata issue in LLM: a valid color-group
operation resolved White, but omitted the corresponding confirmation path, so the
collection step erased the color. The LLM collection resolver now records resolved
color operations consistently; unresolved groups still require input and editing
an unanswered color cannot treat it as previously confirmed any-color permission.
This small LLM fix is separate from production Core integration.
The LLM also derives whether a confirmed, non-null category already exists. An
initial placeholder category is not a previous purchase: answering "One dress,
size M" completes the existing color/budget draft rather than asking keep/reset.
This context is internal to LLM; Core does not need to add another public field.

## Contract review status

Drafts C34/C35 in `core/contract-proposals.md` describe the required production
contract decisions; `docs/contracts.md` is unchanged. C34 explicitly flags the
prototype wrapper's nullable current/different response shape as a freeze decision,
not an automatically additive field change. Its preferred production option is a
separate collection route, subject to owner/team approval; the local preview and
current frontend wrapper remain experimental until that decision. C35 proposes an
optional size allowlist with old scalar/hashes retained. The form previews multiple
size buttons using local `preview_sizes`, which survives local draft saves. Chat
sends this only in the experimental collection DTO as `hard.size_allowlist`, with
scalar size null and its own confirmation path. Replies preserve choices and ask
only unanswered decisions; they never force a single size to continue chatting.
Multiple selections block formal review/creation, not chat. Choosing one size or
explicitly Any removes the list. Formal API/signing support awaits Core agreement.
