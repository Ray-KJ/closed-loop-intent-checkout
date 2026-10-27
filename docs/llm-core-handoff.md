# LLM collection proposal and frontend follow-up

**Status: proposed interface for Core review, not an accepted contract change.**
The LLM branch implements it behind an explicit opt-in. The frontend integration
branch implements the proposed wrapper; Core has not yet been changed to accept it. `docs/contracts.md` remains the agreed protocol.

## Catalog vocabulary — selected approach, Core integration pending

The frontend/LLM owner selected this approach: Core supplies current catalog
options on every Core-to-LLM `/parse` call. Do not use a separate hardcoded
42-color production list in LLM. Core implementation/review is still pending;
this decision does not itself amend the shared contract.

`catalog_options` is accepted on LLM `POST /parse` (optional for compatibility,
expected on the integrated production path):

```json
{
  "categories": ["Trousers", "T-shirt", "Dress"],
  "colors": ["Black", "White", "Dark Blue"],
  "sizes": ["XS", "S", "M", "L", "XL"]
}
```

The colors above are examples, NOT the delivered catalog's full list. Core should
populate the object from the same source as `GET /catalog/options`, after import.
Reuse Core's catalog-options function internally; no HTTP call back to Core is
needed. Core constructs this object rather than requiring it from the frontend.
Wire both current parse paths: `POST /intents/parse` for conversation edits and
the `/parse` call inside `POST /intents` for mandate creation/re-parsing. Supplying
options only during chat would leave creation using different color knowledge.

The three-color dictionaries in the LLM checks/tests are deliberately restricted
synthetic fixtures, not a production allowlist. The supplied CSV vocabulary has
42 colors; `scripts/export_catalog_options.py` can export a gitignored local
snapshot for `check_collection --catalog-options ... --case colors`. Production
must still forward Core's current options, not depend on that snapshot. Preserve
exact names such as `Grey`, `Off White` and `Other Blue`; plain `Blue` is a single
value, not all blue shades. `Other` is a literal catalog color, not the user's
permission to accept any color. A color absent from the supplied options needs
clarification rather than substitution (for example, Gold must not become Yellow).
The LLM never calls Core or the DB. These are allowed values, not stock guarantees
or a per-category list; actual purchasable combinations come from search results.

Without this object, fixed category/size rules and familiar color normalization
still work, but the LLM cannot claim to know all available colors. Core remains
authoritative for exact vocabulary and inventory.

## Assumption 2: collecting answers is separate from a formal mandate

Keep existing `/parse` behavior for callers that do not opt in: positive integer
quantity and `{slots, max_total, reply}`. Existing Core still uses this path and
does not receive collection state. This compatibility path still has the old
quantity/default assumptions; it is not the new conversational UX.

New clients opt into LLM `POST /parse` with `mode: "collect"`:

```json
{
  "mode": "collect",
  "raw_request": "I want navy joggers, size M",
  "current": null,
  "confirmed_fields": [],
  "pending_switch": false,
  "catalog_options": {
    "categories": ["Trousers", "T-shirt", "Dress"],
    "colors": ["Black", "White", "Dark Blue"],
    "sizes": ["XS", "S", "M", "L", "XL"]
  }
}
```

Example response:

`status` here is a conversation status, not a new mandate lifecycle state.

```json
{
  "draft": {
    "slots": [{
      "id": "slot1",
      "hard": {
        "category": "Trousers", "color": ["Dark Blue"], "size": "M",
        "qty": null, "max_price": null
      },
      "soft": []
    }],
    "max_total": null
  },
  "status": "needs_input",
  "confirmed_fields": [
    "slot1.hard.category", "slot1.hard.color", "slot1.hard.size"
  ],
  "missing_fields": ["slot1.hard.qty", "budget"],
  "reply": "How many would you like, and what is your budget?"
}
```

On a follow-up, send the returned `draft` as `current` and returned
`confirmed_fields`. Manual UI answers also add their paths. Null plus a confirmed
color/size path means the shopper explicitly chose any; null without it means
unanswered. Unconfirmed prefills (including old qty 1 / budget 6000) are cleared
before the model sees them and before the response is returned.

| Status | Meaning / action |
|---|---|
| `needs_input` | Missing category, quantity, color/size decision or spending ceiling; ask the missing questions |
| `ready` | Required decisions and at least one spending ceiling are present; allow review, not automatic signing or purchasing |
| `out_of_scope` | Books, electronics or unsupported clothing; redirect to supported categories; never ask for book authors/titles |
| `confirm_switch` | Possible new purchase/category change; ask whether to reuse conditions or start fresh; do not proceed |

`missing_fields` uses `<slot>.hard.<field>`, `budget` (a cart-wide spending ceiling),
and `purchase_scope` (a pending switch). For a switch, the draft is a proposed
category plus retained conditions, NOT an accepted new purchase. Resend
`pending_switch: true` with that draft and confirmations until the user resolves
it. Out-of-scope responses retain a confirmed old draft or return an empty new
draft; status blocks continuing either way.

Readiness is computed in code from the extracted draft/confirmations and supplied
vocabulary, not a model-generated `ready` flag. It is still model extraction,
not proof the natural-language interpretation is correct; shopper review and
Core validation remain required. Soft requirements are optional. At least one
valid cap is required even if the shopper explicitly says 'unlimited'.

## What Core needs to align

1. Call the opt-in shape and validate the collection result as a separate DTO.
   Merely adding `mode` while retaining the old result validator will fail: a
   collection result is not the old `{slots, max_total, reply}` result.
2. Supply `catalog_options` from Core, forward confirmed fields/pending switch
   statelessly, and return all collection metadata to the frontend.
3. Agree the public API with the frontend owner. C34 now prefers a dedicated
   opt-in `/intents/collect`, preserving existing `/intents/parse` types. The
   prototype `collection` wrapper changes nullable-quantity/response types and
   needs an explicit team freeze decision if retained.
4. Do not create/register/sign a formal mandate from `needs_input`, `out_of_scope`
   or `confirm_switch`. Recheck the formal mandate with existing validators and
   spending-ceiling rules once ready. Do not coerce an unknown quantity into 1.
5. The current `POST /intents` re-parses raw text without current. A brief assembled
   via chat/manual edits must retain all confirmed decisions through that path;
   agree a reviewed-draft handoff or reliable full-text reconstruction before
   integration. Never lose the metadata at creation and silently restore defaults.

The nullable quantity belongs ONLY to the new conversation draft. No change to
mandate storage, signed payloads, or formal positive-integer quantity is proposed.
There are no new LLM credentials, DB access or callbacks to Core.

## Frontend implementation — Core integration pending

Implemented on `feat/frontend-llm`. See the [exact proposed public wrapper and test limits](frontend-collection-integration.md). These checks describe frontend code; Core collection/creation alignment is still pending.

- [x] Blank purchase defaults: remove automatic qty 1 / total budget SGD 60.
- [x] Three field states: unanswered, specific value, explicitly any. Show pending
  values as pending; do not render an unknown quantity as a confirmed 1.
- [x] Consume the collection response, never the old `singleFields` mapping for a
  nullable chat draft; preserve it when saving/restoring an unfinished brief.
- [x] Pass manual answers as confirmed fields. Chat edits update the same draft;
  completed fields are not repeatedly asked. Clear confirmations on explicit reset.
- [x] Render `missing_fields` as readable labels; group related questions and offer
  explicit any-color/any-size controls. A blank input alone does not mean any.
- [x] Save unfinished drafts; enable review only for `ready`. Explain what is
  missing beside the action instead of disabling it without an explanation.
- [x] Offer keep-conditions/start-fresh for `confirm_switch`, plus a new-brief action.
- [x] Explain out-of-scope items and offer the three supported clothing categories.
- [x] Stop using `updatedRequest(previous, message)` to append every chat turn into
  the visible "Your request". Keep the transcript in chat; show a readable current
  supported-purchase summary generated from the reviewed draft separately. Rejected
  requests/replies (for example, a book title/refusal) must not enter that summary
  or be reintroduced when Core re-parses on creation. `out_of_scope` keeps the old
  supported brief unchanged; a subsequent supported purchase replaces it after
  resolving keep/reset when needed. Agree how Core receives this summary/reviewed
  draft before replacing the raw text currently needed by `POST /intents`.
- [x] Get category/color/size options from Core. Replace duplicated size
  lists in agent/edit forms. Never treat options as proof every combination exists.
- [x] Replace full-width color checkbox rows with an always-visible, responsive
  multi-select swatch grid; no search input or unanswered-state button. Keep canonical color names visible, show selected colors as removable
  chips, and offer explicit any-color selection separately from unanswered.
  Display every supplied catalog color in the grid; no typing or expansion is
  required. The source of eligibility remains Core, not a local hardcoded list.
  Use labels, focus states and checkmarks; color alone must not communicate selection.
  CSVs provide color names, not verified RGB/hex values: swatches are illustrative,
  with a labeled neutral/hatched fallback for ambiguous Other colors. Product photos
  remain the reference. Visual swatch mappings do not define catalog eligibility.
- [x] Product starting points may suggest category/color/size, but a listing price
  is not a budget and a default quantity is not a user answer; require confirmation.
- [x] Show the LLM's user-language reply without translating it to fixed Chinese;
  display human wording instead of slot ids. Canonical machine values stay English.
- [x] Preserve independent per-item/total caps, ids and explicit removals across
  follow-ups, manual edits, saving, review and final Core mandate creation.
- [x] Keep the main budget control simple; hide the per-unit input while retaining any
  explicit per-unit cap in state, wire data and purchase/signing summaries.
  For a single slot with one chosen variant, total / qty (rounded down to cents)
  could be shown as a derived affordable unit price, and unit cap * qty as a derived
  cart ceiling; the current simplified form omits this display. These would not replace the original
  signed limits. Quantity edits must not silently change either explicit ceiling.
- [x] At `ready`, invite review/signing and optional material/fit/care messages.
  Readiness does not mean a match exists or a purchase/signature already happened.
- [x] Cover English/Chinese, missing qty/budget, explicit any, books, category
  switches and old saved drafts in frontend regression tests.

No separate scenario gallery, multi-product UI or new auth flow is part of this work.

## Size alternatives — C35 collection prototype; formal implementation pending

The current signed `hard.size` and legacy `/parse` remain one enum value or null.
The opt-in unsigned collection prototype can now record "S or M" as accepted
alternatives. Internally the model uses one `hard.size` array; Python returns
`hard: {..., size: null, size_allowlist: ["M", "S"]}` in the collection DTO only.
The optional list is omitted when unused; no list is inserted into old drafts.
Confirmations use `<slot>.hard.size_allowlist`. Unrelated edits preserve it.

The frontend stores alternatives in local `preview_sizes` and sends them back only
for collection. It keeps chatting/saving, displays both size buttons and blocks
formal creation/review before any server write. Collection reports `needs_input`
and `missing_fields: ["size_support"]` when all other decisions are complete; its
reply acknowledges the choices without forcing one or inviting signing. Changing
to one size or explicit Any removes the list and resumes the scalar flow.

"S and M, one each" is mixed-variant allocation: clarify it instead of treating it
as OR or creating extra slots. Formal multi-size validation, matching, price
watches, signing and rollout still require Core/team agreement under draft C35.
The experimental local adapter understands this DTO; production Core integration
is pending. Never send this chat-only field to a legacy formal mandate endpoint.

Color families follow the existing contract: with supplied vocabulary, expand
"dark colors" into Black plus all `Dark ` values and show the whole proposed list
for review/change before signing. This is a suggested concrete selection, not any
color and not evidence that every shade has a matching in-stock variant.

The policy is now centralized in
[`llm_service/color_groups.py`](../llm/src/llm_service/color_groups.py), shared by
both LLM modes. Light also includes White and Off White. Hue families and explicit
reviewable defaults for bright/pastel/neutral/warm/cool/earth are documented in
the [LLM README](../llm/README.md#shared-color-policy). The model now emits one
instruction in each internal `hard.color`, instead of a redundant array plus
`color_selections`. Python resolves it into the existing public color list/null;
Core/frontend responses and signed payloads keep their current format. New group names/aliases or
membership changes should be made there with policy tests, not in two prompts.
No change to Core storage or the signed color-list type is required. Core still
must supply current vocabulary; these lists are not inventory guarantees.

Production interface and size-list decisions are now draft C34/C35 in
[the contract proposal log](../core/contract-proposals.md). No formal contract was
changed. The prototype collection wrapper is not assumed freeze-compatible: C34
asks Core/team to choose a separate production collection route or an explicitly
approved version/exception. C35 proposes a new optional signed size allowlist,
never a silent type replacement of the current scalar `hard.size`.
