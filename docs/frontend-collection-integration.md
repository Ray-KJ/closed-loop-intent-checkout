# Frontend requirement collection integration

The frontend uses the Core route accepted in C34: `POST /intents/collect`.
Core reads catalog options, calls LLM `/parse` with `mode: "collect"`, and relays
its bare collection result. The browser never calls LLM or holds a provider key.
Existing `/intents/parse` and signed mandate types are unchanged.

## Conversation boundary

Send the usual `X-Demo-User` header and a flat body:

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
  "confirmed_fields": [],
  "pending_switch": false
}
```

The result is not wrapped in `collection`:

```json
{
  "draft": {
    "slots": [{
      "id": "slot1",
      "hard": {"category": null, "color": ["White"], "size": null, "qty": null, "max_price": null},
      "soft": []
    }],
    "max_total": 5000
  },
  "status": "needs_input",
  "confirmed_fields": ["slot1.hard.color", "max_total"],
  "missing_fields": ["slot1.hard.category", "slot1.hard.size", "slot1.hard.qty"],
  "reply": "I suggest White; you can check or change it. What category, size and quantity?"
}
```

White above illustrates a restricted test catalog, not a fixed production palette.
Only the collect call receives Core's current `catalog_options`; legacy parsing
and creation-time re-parsing do not. A 404/405 means chat is unavailable; 401, 422
and 503 retain their actual error meaning. Core mode never falls back to demo.
The obsolete collection wrapper and legacy parse result are not valid chat DTOs.

## Draft and size behaviour

- Quantity and budgets start blank. Confirmed null color/size means explicit Any;
  unconfirmed null means unanswered. No inferred quantity 1 or SGD 60 budget.
- The frontend edits one product slot. Color lists are alternatives; size is a
  single string or explicit Any. Size buttons replace the previous choice.
- C35 is deferred. "S or M" asks for one size, leaves public size null and
  unconfirmed, and preserves the other choices. A later "M" completes that field.
  No `size_allowlist` or `.hard.size_allowlist` confirmation is sent or accepted.
- Old local `preview_sizes`, wire size lists, array-valued sizes and old size
  metadata are migrated to an unanswered size. The UI asks the shopper to choose
  one. Other confirmed fields, quantities, caps, soft ids and conversation survive.
  Neither an arbitrary size nor Any is silently selected. Repeated reload is safe.
- `out_of_scope` preserves the supported brief; rejected requests and the transcript
  stay in chat. `confirm_switch` offers keep/reset and blocks review until resolved.
- Readiness is checked locally; a server ready label cannot bypass missing choices.
  Optional material, fit and care requirements remain welcome after completion.
- A bare amount such as `80` sets the total budget only when budget is the sole
  missing decision. If quantity and budget are both missing, it stays ambiguous.
  Explicit keep-current replies resolve scope once and preserve all confirmed
  choices and soft ids. Budget-only edits do not start a new purchase.
- Short answers such as `80 dollars, one and m` retain the message's language.
  Collection validates obvious English/Chinese reply mismatches and the ready
  action, with at most one reply-only repair within the same provider deadline.
  Ready replies direct the shopper to review/sign; they do not add a generic
  "confirm whether to continue" decision. Explicit reply-language requests take
  priority; other languages continue to use the multilingual model instructions.
- Drafts/conversation are stored locally per identity. Older pre-confirmation
  defaults still require fresh quantity/budget confirmation. Starting product
  options are suggestions; their prices never become the shopper's budget.
- All API colors remain visible as named swatches and removable chips. Swatches
  are illustrative. Production family interpretation stays in LLM; demo parsing
  remains a visibly labelled deterministic simulator.

## Store clauses in chat

The browser resolves explicit positive store clauses against the loaded
`GET /catalog/sellers` names and IDs, including a trailing clause in a mixed
request such as `one black M dress with cat pattern on top and only from Relay Clothing`.
Positive relative clauses such as `a black dress that's from Relay Clothing`
and ordinary source clauses such as `a black dress from Relay Clothing` map to
that store as well. The word `only` is not required. Negated, tentative and
unknown-store source clauses do not guess an ID.
It sends only the clothing request to collection and updates the unsigned
`seller_allowlist` after collection succeeds. The reply confirms the actual
Allowed stores selection and asks the shopper to check it before signing.
A standalone recognized restriction needs no model call. Unrecognized names,
exclusions and ambiguous clauses do not guess or invent seller IDs. Collection
failure/refusal does not partially update permissions. The shopper can always
change the same Allowed stores controls before signing.

This adds no collection DTO fields or Core routes. LLM never sets seller IDs or
treats seller restrictions as product evidence. Existing saved soft entries are
not silently deleted; remove an older misplaced store condition in the form.

## Creation and approval

Create using existing `POST /intents {raw_request, mode}`, then PATCH the exact
reviewed slot, both original caps, allowed stores and expiry before confirmation.
The natural-language request is reconstructed from current confirmed choices,
without the transcript or rejected purchases. If creation/re-parsing fails, stop
and show the error; never sign a substitute draft. C34 reviewed_draft remains deferred.

The UI's historical `hard.max_price` stores the total budget; `unit_max_price`
stores the per-unit cap. Wire serialization maps them to `max_total` and
`slots[0].hard.max_price`. Neither cap is replaced by a calculated equivalent.
The per-unit input stays hidden, while explicit caps remain in review/signing.

## Verification

`make frontend-check` runs lint, tests and build. Tests cover the flat route/body,
error mapping, single-size selection, legacy-draft migration, pending-vs-Any,
confirmed choices, both caps and existing purchase lifecycle behaviour.
`make llm-check` covers collection DTOs and ambiguity normalization offline.
Real Core/LLM/Groq checks must validate both the question and structured state;
mock tests alone do not establish natural-language accuracy or complete checkout.

The optional collection-preview adapter now mirrors `/intents/collect` and its
bare response. It remains isolated, disables purchases and has separate storage;
normal Core mode uses the real Core route and does not require the adapter.
