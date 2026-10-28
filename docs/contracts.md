# Contracts

The shapes every part of the system agrees on. Frontend, Core and the LLM service each build against this file; a change here is a team decision, not a local edit. Status: **DRAFT until the freeze on Wed 2026-10-21.** From the freeze, what the frontend sees (routes, request and response fields, mandate states, error statuses and reasons) changes only by addition: a new optional field at most, never a rename, a removal, or a change of type or meaning. Core-to-LLM shapes (section 5, "Core ↔ LLM service") and Core's internals are not frozen. Items marked [open] need a decision before the freeze.

## Conventions

- **Money** is an integer in cents, with currency `SGD`. `4999` = $49.99. Never floats.
- **Times** are ISO 8601 in UTC (`2026-10-10T08:00:00Z`). Every time inside a hashed or signed payload is written exactly `YYYY-MM-DDTHH:MM:SSZ`: second precision, literal `Z` (not `.000Z`, not `+00:00`). The same moment written another way hashes differently, so Core keeps a signed payload's strings exactly as signed, or renders times with one shared formatter.
- **IDs** are prefixed strings: `int_` intent, `usr_` user, `prd_` product, `var_` variant, `sel_` seller, `ord_` order, `run_` agent run. Products keep the H&M article/product code inside the ID (`prd_0525500`, `var_0525500003_M`).
- **Canonical JSON** (used for signing and hashing): RFC 8785 (JCS): keys sorted by UTF-16 code units, no whitespace, UTF-8. Use a JCS library (Python `rfc8785`, JS `canonicalize`), never `sort_keys`, which sorts differently once keys are non-ASCII. RFC 8785 does not normalize unicode, so a precomposed `é` and `e` + combining accent hash differently. Every component that hashes uses the same helper.
- **Hashes:** both the passkey challenge and `checkout_hash` are `sha256` over canonical JSON. The `"sha256:<hex>"` form is for storage and display only. A passkey challenge is the raw 32-byte digest (WebAuthn carries it base64url-encoded inside `clientDataJSON`), never the UTF-8 text `sha256:...`. A passkey *registration* challenge (section 8) is different: 32 random bytes from Core, not a hash.
- **Numbers in hashed or signed payloads** are integers within ±(2^53 − 1). No floats anywhere in them, not only for money: RFC 8785 float formatting is easy to get subtly wrong across languages, and larger integers lose precision in JavaScript. Core's helper rejects anything else, naming the field.
- **Lists in hashed or signed payloads** are either sets or sequences, and every list field is classified as one before it is valid. **Sets** (order means nothing): `hard.color`, `seller_allowlist`, and any future list-valued `hard` field. Core sorts them in code-point order and removes duplicates on every write, so two lists with the same members always hash the same. **Sequences** (order is kept): `slots` and `soft`, in the user's order, and cart `items`, ordered by their slot's position in the mandate (never the agent's pick order).
- **Reference hashes.** Every component that hashes should reproduce these values in a test:
  - the section 2 example cart: `sha256:c99a2cc9be87064e560e49e007026819bca8bbb934cf74fa50299138e2ce60b9`;
  - the signed fields of the section 1 joggers mandate: `sha256:86b80bd58404f09406dee327dfbb0d639e8f0771fedfe6d5b6b889aad2685e88`;
  - the signed fields of the section 1 two-slot outfit: `sha256:3b3fff0f0dff920404bd8d4e740f54d01af26878ecb2e38772bf72f6623c9ac7`. It is the only vector with more than one slot, so it is the one that catches a component reordering arrays.

## 1. Mandate

What the user wants, signed by their passkey. Created by `/parse`, edited by the user while `DRAFT`, frozen once `APPROVED`.

```json
{
  "intent_id": "int_7f3a",
  "user_id": "usr_01",
  "raw_request": "navy cotton joggers, size M, under $60, relaxed fit",
  "mode": "autonomous",
  "slots": [
    {
      "id": "slot1",
      "hard": {
        "category": "Trousers",
        "color": ["Dark Blue"],
        "size": "M",
        "max_price": 6000,
        "qty": 1
      },
      "soft": [
        { "id": "s1", "text": "cotton" },
        { "id": "s2", "text": "relaxed fit" }
      ]
    }
  ],
  "max_total": null,
  "seller_allowlist": null,
  "expires_at": "2026-10-11T08:00:00Z",
  "status": "APPROVED",
  "signature": { "credential_id": "...", "authenticator_data": "...", "client_data_json": "...", "signature": "..." },
  "checkout_hash": null,
  "created_at": "2026-10-10T08:00:00Z"
}
```

A mandate with two slots, an outfit from one seller (signed fields only; `raw_request`: "navy joggers and a black tee, size M, about $100 in total, relaxed-fit joggers, cotton tee"):

```json
{
  "intent_id": "int_8b21",
  "user_id": "usr_01",
  "mode": "confirm",
  "slots": [
    { "id": "slot1",
      "hard": { "category": "Trousers", "color": ["Dark Blue"], "size": "M", "max_price": null, "qty": 1 },
      "soft": [ { "id": "s1", "text": "relaxed fit" } ] },
    { "id": "slot2",
      "hard": { "category": "T-shirt", "color": ["Black"], "size": "M", "max_price": null, "qty": 1 },
      "soft": [ { "id": "s1", "text": "cotton" } ] }
  ],
  "max_total": 10000,
  "seller_allowlist": ["sel_03", "sel_07"],
  "expires_at": "2026-10-11T09:00:00Z"
}
```

- `mode`: `autonomous` (the check is a gate: no checkout on a fail) or `confirm` (the check is shown on the review screen; the user approves the cart with the passkey).
- `slots`: 1 to 3 item slots; a single-item mandate is a list of one. Each slot has an `id` (`slot1`, `slot2`, `slot3`), its own `hard` constraints and its own `soft` list. A soft constraint meant for every item ("everything in cotton") is copied into each slot. `POST /intents` and `PATCH` reject an empty list or a fourth slot (422).
- `hard` fields are checked in code and use catalog vocabulary: `category` = H&M `product_type_name`, `color` = a list of H&M `colour_group_name` values (a set; see Conventions). `qty` is required, an integer of at least 1. Every other `hard` field may be `null` (no constraint); an empty `color` list is invalid. A `color` value no variant has is a 422 that lists the allowed values. `size` is one of `XS`, `S`, `M`, `L`, `XL` (one set for all three categories); any other value is a 422 that lists them. A vague colour ("dark colours") is expanded by `/parse` into concrete values, which the user sees and signs.
- `max_total` and `hard.max_price`, when not `null`, are integers of at least 1; `0` or a negative value is a 422 on `POST /intents` and `PATCH`. A ceiling no price can meet would sign a mandate that can never be used.
- `max_price` is per unit: an item passes if `unit_price <= max_price`. The whole cart is limited by `max_total`: `cart.total <= max_total`, where `cart.total` is the sum of `unit_price × qty`.
- **Spending ceiling:** every signed mandate has one. `max_total` may be `null` only if every slot has a `max_price` ("under $60 each" is bounded by the sum of `max_price × qty`). A draft may be unbounded while the user edits it; `POST /intents/{id}/register` rejects it with reason `unbounded`, so it can never be signed.
- `soft` constraints are anything without a structured catalog field (material, care, fit, style). These go to the LLM judge. Soft ids are unique within their slot.
- **What gets signed:** the passkey challenge is the raw 32-byte digest `sha256(canonical({intent_id, user_id, mode, slots, max_total, seller_allowlist, expires_at}))` (see Conventions). `status`, `signature` and `checkout_hash` are excluded, because they change after signing.
- `seller_allowlist`: `null` = any seller; otherwise a non-empty set of `seller_id`s (see Conventions), checked against the cart's one seller. An empty list is invalid (422), the same as an empty `color` list: `[]` sent to mean "no filter" would sign a mandate no cart can fill.
- `expires_at` defaults to `created_at` + 24 hours, set by Core when `POST /intents` creates the mandate. The user may change it while `DRAFT` through `PATCH`; `/parse` and `POST /intents` never set it.
  - **Input:** an RFC 3339 timestamp with an explicit offset (`2026-10-20T18:00:00+08:00`, `2026-10-20T10:00:00.000Z`). Core converts it to UTC, drops fractional seconds (never lengthening the permission) and stores it as `YYYY-MM-DDTHH:MM:SSZ` (see Conventions), never the client's string. A timestamp without an offset, or `null`, is a 422. So is a time with no four-digit-year UTC form (before year 1000 or after 9999 once moved to UTC), checked before the range.
  - **Range:** `now + 1 h <= expires_at <= now + 30 d`, where `now` is the time of the check. Checked by `PATCH` when it receives `expires_at`, and again by `POST /intents/{id}/register`, since a draft can sit until a value valid at `PATCH` is not (and the default is checked nowhere else). Reasons: `expires_too_soon`, `expires_too_late`. Not checked at `/sign`: a `REGISTERED` mandate cannot be edited. An `expires_at` already passed moves the mandate to `EXPIRED` instead (section 4).
  - It is a signed field, so it is fixed before signing.
- **Read-only fields.** Every mandate a route returns also carries `expired` and `watching` (section 5, "Mandate view"). Core computes both on each read and never saves or signs them.

## 2. Cart

What the agent proposes. One seller per cart, and exactly one item per mandate slot.

```json
{
  "intent_id": "int_7f3a",
  "seller_id": "sel_03",
  "items": [
    { "slot": "slot1", "variant_id": "var_0525500003_M", "product_id": "prd_0525500", "qty": 1, "unit_price": 4999 }
  ],
  "total": 4999,
  "currency": "SGD"
}
```

- **The agent proposes only `slot`, `variant_id` and `qty` for each item.** Core fills in `seller_id`, `product_id`, `unit_price` and `total` from the database. Prices the agent writes are never trusted.
- Each item names the slot it fills, and the slot is part of the hash, so the paid cart records which item was checked against which constraints. Items are ordered by their slot's position in the mandate (see Conventions). A pick that does not fill every slot exactly once, from one seller, is rejected before it becomes a cart (section 5).
- **Sellers are synthetic:** the generated layer (D18) assigns every product to a seller, and each seller stocks every catalog category, so an outfit can be filled from one seller. `seller_allowlist` (section 1) is checked against the cart's `seller_id`.
- `checkout_hash = sha256(canonical(cart))`. It is written to the mandate when the cart passes the check (autonomous), or by `/approve-cart`, after the assertion is verified, together with the approval record (confirm; see section 4). Checkout is rejected if the cart being paid for hashes differently.

## 3. Verdict

The result of checking one cart against one mandate.

```json
{
  "intent_id": "int_7f3a",
  "cart_hash": "sha256:9c1e...",
  "overall": "fail",
  "constraints": [
    { "constraint": "slot1.hard.size", "result": "pass", "actor": "rule_engine",
      "evidence": { "field": "variant.size", "value": "M" } },
    { "constraint": "slot1.hard.max_price", "result": "pass", "actor": "rule_engine",
      "evidence": { "field": "item.unit_price", "value": 4499 } },
    { "constraint": "slot1.soft.s1", "result": "fail", "actor": "llm_judge",
      "evidence": { "quote": "stretch polyester twill", "source_field": "detail_desc" },
      "model": "<model id>" }
  ],
  "checked_at": "2026-10-10T08:02:11Z"
}
```

- `constraint` names the slot it checks: `slot1.hard.size`, `slot1.soft.s2`, so the review screen can show which item failed. The cart-wide budget is `max_total` (evidence `cart.total`), present only when `max_total` is not `null`. `qty` has no verdict row: a quantity that differs from its slot's is rejected before the check (section 5).
- The seller check is the row `seller_allowlist`, actor `rule_engine`, evidence `{"field": "cart.seller_id", "value": "sel_03"}`, present only when `seller_allowlist` is not `null`.
- `result` per constraint: `pass` | `fail` | `exception` (cannot tell; the user decides by approving or rejecting the cart).
- `overall`: any `fail` → `fail`; otherwise any `exception` → `exception`; otherwise `pass`.
- **Quote guard (enforced in Core):** a judge verdict whose `quote` is not an exact substring of the named product field is downgraded to `exception`. The judge cannot pass or fail anything on evidence that is not in the listing.
- **Fail closed:** if the LLM service errors or times out, the affected soft constraints are `exception`, never `pass`.
- Such a row's `evidence` is still an object, `{"quote": null, "source_field": null}`: no quote was read, so both are `null`. It is never `null` itself, so a reader can always test `evidence.quote`. Its `model` is `null`, not left out: no model answered.
- Evidence field names: the category row's `field` is `product.category` and the colour row's is `variant.color`, beside `variant.size` and `item.unit_price` above (C28 a).
- A hard field that is `null` (`category`, `color`, `size`, `max_price`) has no row, as for `max_total` (C28 b).
- Row order: for each slot in mandate order, its hard rows (category, colour, size, `max_price`), then its soft rows in the slot's order; then `max_total`, then `seller_allowlist` (C28 c).
- A row the quote guard downgrades to `exception` has evidence `{"quote": null, "source_field": null}`, since no quote is backed by the listing, and keeps the judge's `model`, since a model did answer (C28 d).
- A constraint the judge left out of its answer is `exception` with that null evidence and `model` `null`, as for an LLM failure. On a duplicate `constraint_id` the first row wins; rows for ids not asked about are ignored (C28 e).
- `actor` values: `user` | `agent` | `rule_engine` | `llm_judge` | `platform_ops`. The same set is used in the lifecycle log.

## 4. Lifecycle

States: `DRAFT → REGISTERED → APPROVED → FULFILLING → COMPLETED | COMPLETED_WITH_EXCEPTIONS | FAILED | REVOKED | EXPIRED`. An `APPROVED` mandate may also be *watching* for a price drop (below). That is a read-only flag, not a state.

| From | To | Trigger | Actor | Guard |
|---|---|---|---|---|
| — | DRAFT | `POST /intents` | user | `/parse` returned a mandate |
| DRAFT | REGISTERED | user confirms the parsed mandate | user | the mandate has a spending ceiling and `expires_at` is in range (section 1); otherwise rejected with every failing reason |
| REGISTERED | APPROVED | passkey signature verified | user | signature over the canonical mandate, with user verification, by a passkey of the mandate's user (section 8) |
| APPROVED | FULFILLING | checkout | platform_ops | see "Checkout" below |
| FULFILLING | COMPLETED | delivery matches the mandate | platform_ops | escrow released (escrow → seller) |
| FULFILLING | COMPLETED_WITH_EXCEPTIONS | delivered; the cart had `exception` constraints, and the user approved it with the passkey while they were shown on the review screen (no separate per-exception step, D33) | platform_ops | escrow released (escrow → seller) |
| FULFILLING | FAILED | delivery mismatch; the dispute refunds | platform_ops | escrow refunded |
| DRAFT, REGISTERED, APPROVED | REVOKED | user revokes before payment | user | — |
| FULFILLING | REVOKED | user revokes before the seller ships | user | `order.shipped_at` is null; escrow refunded |
| DRAFT, REGISTERED, APPROVED | EXPIRED | `now >= expires_at` (the exact instant is expired) | platform_ops | — |

- **Terminal states** (COMPLETED, COMPLETED_WITH_EXCEPTIONS, FAILED, REVOKED, EXPIRED) never transition again, and no payment is accepted under them.
- After shipment, revocation is rejected; the order goes to the delivery check or a dispute.
- **One cart is one order**, however many items it holds: one checkout, one escrow hold, one delivery, one dispute. Delivery and disputes are all-or-nothing for the order; there is no partial release or refund.
- **Runs and watching.** A run is one pass of the orchestrator: agent loop, pricing, check, then checkout (autonomous, verdict `pass`) or waiting for `/approve-cart` (confirm). `POST /intents/{id}/run` starts one (trigger `user`); a price drop starts one (trigger `price_drop`). A run never moves the mandate except through checkout, so an `APPROVED` mandate stays `APPROVED` whatever the run finds. A run ends with one outcome: `checked_out`, `awaiting_approval`, `blocked` (autonomous, verdict not `pass`), `no_match` (12 steps with no accepted pick), `checkout_failed` (reason `insufficient_funds` or `cart_changed`), or `stopped` (reason `expired` or `revoked`). Or it fails on an error (reason `llm_unavailable` or `internal_error`).
  - Checkout's `out_of_stock` and `cart_hash_mismatch` (the price changed since the check) both end the run `checkout_failed` with reason `cart_changed`, as `/approve-cart`'s 409 `cart_changed` does (C32 a).
  - The stop check reads the mandate, unlocked, before each agent step, after the loop, and before ending `blocked` or `awaiting_approval`; on the autonomous path with verdict `pass`, checkout's own lock decides instead. So a revoke that lands after the last check of a confirm or blocked run still records that outcome on a `REVOKED` mandate, and `/approve-cart` then refuses the terminal mandate. An autonomous run revoked during the judge call still records its passing cart and `checkout_hash`; checkout then refuses the terminal mandate under its lock before any money moves, and the run ends `stopped`/`revoked` (C32 b).
  - Expiry noticed between steps stops the run `stopped`/`expired` without writing `EXPIRED` (a run never moves the mandate except through checkout); expiry noticed by checkout writes `EXPIRED`, because checkout commits the move (D16). The read side reports `expired` either way (C32 c).
  - Accepted for now; fix queued before the demo: a run that finds its mandate in another non-`APPROVED` status (such as `FULFILLING`, moved by `/approve-cart` of an earlier run's cart) fails with reason `internal_error` (C32 d).
  - Accepted for now; fix queued before the demo: a confirm run whose check fails (verdict `fail`) ends `awaiting_approval`, with `cart_approval_options` `null` and no watch, so the page shows no approve button; `/approve-cart` would refuse that cart with `verdict_fail`. This answers C28 (i) for now (C32 f).
- **Watching.** A mandate is watching while it is `APPROVED`, not expired, and its latest run ended `no_match` or `blocked`. It does not fail. A blocked run keeps watching so that a cheaper look-alike crossing the price line first does not end the watch (D40). The next run leaves the look-alike out of the agent's search results when the look-alike failed a row about the product itself (C23, section 5 "Core ↔ LLM service"). When a variant's price goes down, Core starts a run for every watching mandate, of any user, that has a slot whose `category` is the variant's product's category and whose `max_price` is `null` or at least the new price. A slot whose `category` is `null` never fits a price drop (C24). A mandate with a run in progress is skipped. A price rise starts nothing. In the demo, the only thing that changes a price is the demo control (`POST /demo/variants/{variant_id}/price`, section 5). A watching mandate still expires at `expires_at` (D16, D22), and then no run starts. The check is unchanged: `max_price` and `max_total` are hard constraints, so a cart above them fails before money moves.
- **Checkout is one database transaction:** the cart hash equals `checkout_hash`, then the verdict check (autonomous: a verdict with `overall = pass` whose `intent_id` matches the mandate and whose `cart_hash` matches the cart being paid for; confirm: a stored approval record whose `intent_id` matches the mandate and whose `cart_hash` matches the cart being paid for), then the mandate moves APPROVED → FULFILLING, then the wallet is debited into escrow. All of it happens or none of it does.
- **Approval record** (confirm mode), read by the confirm branch above:

```json
{ "intent_id": "int_7f3a", "cart_hash": "sha256:9c1e...", "credential_id": "...",
  "assertion": { "authenticator_data": "...", "client_data_json": "...", "signature": "..." },
  "approved_at": "2026-10-10T08:05:00Z" }
```

  Written only by `/approve-cart`, and only after the assertion is verified. The raw assertion is kept so the approval can be re-verified later, the same as the mandate's `signature` (section 1). `/approve-cart` refuses a cart whose verdict is `overall: fail` (`verdict_fail`): in confirm mode the user may approve a cart that passed or has `exception` rows, never one that failed a constraint they signed.
- Every transition writes a log entry:

```json
{ "intent_id": "int_7f3a", "from": "APPROVED", "to": "FULFILLING", "actor": "platform_ops",
  "reason": "autonomous checkout, verdict pass", "at": "2026-10-10T08:02:12Z" }
```

## 5. Endpoints

### Frontend ↔ Core

**Who is calling.** Every request except `/health` and `/webhooks/stripe` carries `X-Demo-User: <user_id>`, set by the frontend's demo user switcher. A missing or unknown user is a 401. `user_id` is never read from a request body: `POST /intents` stamps it from the header, and the passkey routes use it. This picks a user; it does not prove who the user is (section 8, "Users"). Every `/intents/{id}` route answers only for a mandate whose `user_id` is the caller's; for anyone else's it returns 404, the same as a mandate that does not exist, so the response does not reveal that it exists. `GET /orders/{id}`, and any dispute route a user can call, follow the same rule for an order whose mandate is another user's, and `GET /orders` lists only orders whose mandate is the caller's. `/wallet`, `/wallet/topup` and `/wallet/demo-funds` act only on the caller's wallet. `/orders/{id}/ship`, `/orders/{id}/deliver` and `/demo/variants/{variant_id}/price` are demo simulator routes and stay open to any user (section 8, "Users"; D37). The price route's answer lists only the runs it started for the caller's own mandates, so it reveals nothing of other users'.

| Method | Path | Does |
|---|---|---|
| POST | `/intents` | `{raw_request, mode}` → 201, the mandate view in `DRAFT` (Core calls `/parse`; Core sets `user_id` from the header and the default `expires_at` = `created_at` + 24 h) |
| POST | `/intents/parse` | `{raw_request: string, current: {slots, max_total} \| null}` → `{slots, max_total: int \| null, reply: string \| null}`. Stateless: Core calls `/parse` and writes nothing. `current` is the draft being edited, or `null`; `reply` is text for the chat, or `null` when the LLM service gives none. The frontend uses it for its multi-turn brief, then creates the mandate with `POST /intents` and sets the fields with `PATCH` |
| POST | `/intents/collect` | `{raw_request: string, current: chat draft \| null = null, confirmed_fields: [string] = [], pending_switch: bool = false}` → the **Collection result** (below). Stateless: Core reads its catalog options, calls `/parse` in collect mode, and writes nothing. A chat draft is `{slots: [{id, hard: {category, color, size, max_price, qty: int \| null}, soft}], max_total}`: the frontend's unsigned chat draft, where a `null` `qty` means not answered yet. It is not a mandate and is never signed; the frontend creates the mandate with `POST /intents` and sets its fields with `PATCH`. `POST /intents/parse` is unchanged (C34 c, D41) |
| PATCH | `/intents/{id}` | edit `slots` / `max_total` / `seller_allowlist` / `expires_at` while `DRAFT` (1 to 3 slots; `seller_allowlist` is `null` for any seller or a non-empty set, and `[]` is a 422, section 1; Core sorts and dedupes set-valued fields, see Conventions). `expires_at` input, rendering and range as in section 1; out of range is a 422 with `expires_too_soon` or `expires_too_late`. Returns the mandate view as stored. The frontend sends one slot; Core accepts 1 to 3 |
| POST | `/intents/{id}/register` | → `REGISTERED`; returns the request options (below): `challenge` is the raw 32-byte digest of section 1, base64url, and `allowCredentials` lists the user's passkeys. Rejects with every failing reason, in this order: `unbounded` (no spending ceiling), then `expires_too_soon` or `expires_too_late` (section 1); the mandate stays `DRAFT`. An `expires_at` already passed moves it to `EXPIRED` (section 4) |
| POST | `/intents/{id}/sign` | passkey assertion `{credential_id, authenticator_data, client_data_json, signature}` → `APPROVED`. Core recomputes the challenge from the stored mandate and runs the checks in section 8 ("Verification"); `credential_id` must belong to the mandate's `user_id`. Returns the mandate view, `APPROVED` |
| POST | `/intents/{id}/run` | starts a run (section 4, "Runs and watching") on an `APPROVED` mandate, including a watching one → 202 `{intent_id: string, run_id: string}`. Core inserts the run and returns at once; progress is on the events stream and in `GET /intents/{id}` (D15). Takes no idempotency key: a second `/run` while a run is in progress is 409 `run_in_progress`; one after it ended starts a new run, which replaces the latest cart |
| GET | `/intents/{id}/events` | live progress stream (server-sent events) for the agent screen; format in "Events stream" below. Read with `fetch`, which sends `X-Demo-User` like any other request; the browser's `EventSource` cannot, so it is not used, and there is no query parameter or cookie. D37's rule applies as for every `/intents/{id}` route: another user's mandate is a 404 |
| GET | `/intents` | the mandates of the user in `X-Demo-User`, never another user's: `[mandate]`, each in the section 1 shape plus a read-only `expired` and `watching` (the mandate view, below; no cart, verdict or log; those come from `GET /intents/{id}`), newest `created_at` first, no paging. `status` is as stored: a mandate whose `expires_at` has passed keeps its status until a transition moves it to `EXPIRED` (D16). `expired` is computed by Core on each read and never saved: `true` when `now >= expires_at` and `status` is `DRAFT`, `REGISTERED` or `APPROVED` (D22), otherwise `false`. The page shows it and does no time comparison of its own (D36) |
| GET | `/intents/{id}` | the intent detail (below): the mandate view, its latest cart, that cart's verdict, the log, the latest run and its steps, the order ID, and the two options fields. The mandate carries the same read-only `expired` as `GET /intents`: computed by Core on each read and never saved, `true` when `now >= expires_at` and `status` is `DRAFT`, `REGISTERED` or `APPROVED` (D22), otherwise `false`. The page shows it and does no time comparison of its own (D36). The detail also carries two fields, both always present and at most one non-null, rebuilt from stored data on each read (Core stores no challenge for mandates): `signing_options` when `status` is `REGISTERED`, so a reload can resume signing; `cart_approval_options` when the mandate is in confirm mode, `APPROVED`, and its latest cart has no approval record yet and a verdict that is not `fail`. Each holds the same fields `/register` returns (`challenge`, `rpId`, `allowCredentials`, `userVerification: "required"`, `timeout`). `signing_options.challenge` is the digest of section 1; `cart_approval_options.challenge` is the cart hash as the raw 32-byte digest, the value `/approve-cart` checks. Both are `null` when `expired` is `true` (D38) |
| POST | `/intents/{id}/approve-cart` | confirm mode: verifies the passkey assertion over the cart hash, writes the approval record and `checkout_hash`, then runs checkout. Checks before writing: the mandate is in confirm mode and `APPROVED`; `credential_id` belongs to the mandate's `user_id` (any of the user's passkeys, not necessarily the one that signed the mandate); the challenge is the cart hash as the raw 32-byte digest, not the `"sha256:<hex>"` text; the assertion passes the checks in section 8 ("Verification"), including user verification. Refuses a cart whose verdict is `fail` (`verdict_fail`, section 4), and one whose price or stock changed since the check (`cart_changed`, D14). Takes `Idempotency-Key` (below). → 200 `{intent_id: string, status: "FULFILLING", order_id: string}` |
| POST | `/intents/{id}/revoke` | revoke (rules in section 4). If `expires_at` has passed but the stored status hasn't caught up, returns 200 with the new status `EXPIRED`, not an error: no payment can happen, which is what the user wanted. Core persists and logs the move to `EXPIRED` with actor `platform_ops` (not `REVOKED` by the user, since time ran out first); the frontend shows "this request had already expired". Returns the mandate view with its new status |
| GET | `/catalog/search` | `q, category, color, size, max_price` → `{products: [product]}` (product below), every product with only its matching in-stock variants. Rules: at most 20 products, by relevance (`ts_rank`) when `q` is given, then by `product_id`; variants by `variant_id`; no paging. Every given filter holds on the same variant. `max_price` is inclusive and at least 0. A blank or whitespace-only value is no filter. An unknown parameter is a 422. `category` and `color` are exact, case-sensitive catalog values: a `category` outside `Trousers`, `T-shirt`, `Dress` is a validation 422; a `color` no variant has is a 422 `unknown_value` with `field` and `allowed`. A `size` outside `XS`–`XL` matches nothing. `q` is English full-text over `prod_name` and `detail_desc`, every word required |
| GET | `/catalog/products/{id}` | one product (the product shape below), with every in-stock variant (`variants` is `[]` if none is in stock); stock is not exposed. An unknown `product_id` is a 404 |
| GET | `/catalog/sellers` | `{sellers: [{seller_id: string, name: string}]}`: every seller, ordered by `seller_id` |
| GET | `/catalog/options` | `{categories: [string], colors: [string], sizes: [string]}`, the values Core checks against: `categories` = D24's three in that order (`Trousers`, `T-shirt`, `Dress`); `colors` = every colour any variant has, in stock or not, sorted (the same list a colour 422 gives as `allowed`); `sizes` = `XS`, `S`, `M`, `L`, `XL` (D29) |
| GET | `/wallet` | the caller's wallet: `{balance, escrow_held, entries}`. `balance` is the sum of `wallet:<caller>` entries; `escrow_held` is the sum of `amount` over the caller's orders whose `escrow` is `HELD` (section 6), 0 if none; `entries` are the caller's wallet-account entries in the wallet shape below, newest first. Both sums are computed on read, never stored (D12) |
| POST | `/wallet/topup` | `{amount}` (integer cents, at least 1) → `{client_secret: string}`. The wallet is credited only by the verified webhook, never by this call |
| POST | `/wallet/demo-funds` | demo only, always on: `{amount}` (integer cents, `1 <= amount <= 100000`, otherwise 422) → credits the caller's wallet from the `seed` account (section 6), no Stripe. Takes `Idempotency-Key` (below); without one, Core makes a fresh key, so a retried request credits twice. Returns the caller's wallet in the `GET /wallet` shape (D38) |
| POST | `/webhooks/stripe` | Stripe only; signature-checked, duplicate-safe |
| GET | `/orders` | the orders whose mandate's `user_id` is the caller's, never another user's (D37): `{orders: [order view]}` (section 6), newest `created_at` first, no paging |
| GET | `/orders/{id}` | the order view (section 6) plus the paid cart's `verdict` (section 3) and the mandate's `log` (section 4) |
| POST | `/orders/{id}/ship` | demo simulator: sets `shipped_at` → 200, the order view |
| POST | `/orders/{id}/deliver` | demo simulator: `{matches: bool}`, only after shipping. `true` releases escrow and ends the mandate `COMPLETED`, or `COMPLETED_WITH_EXCEPTIONS` if the paid cart had `exception` rows; `false` refunds and ends it `FAILED` → 200, the order view |
| POST | `/demo/variants/{variant_id}/price` | demo control for the price trigger: `{price}` (integer cents, `1 <= price <= 1000000`, else 422) sets the variant's price. A drop starts runs for watching mandates (section 4); a rise starts none → 200 `{variant_id: string, product_id: string, previous_price: int, price: int, runs_started: [{intent_id: string, run_id: string}]}`, `runs_started` listing only the caller's mandates. Open to any user |
| POST | `/passkeys/register/begin` | → WebAuthn creation options: `rp` (`id`, `name`), `user` (`id`, `name`, `displayName`), `challenge` (32 random bytes, base64url), `pubKeyCredParams` (ES256, RS256), `excludeCredentials`, `authenticatorSelection.userVerification: "required"`, `attestation: "none"`, `timeout`. Core stores the challenge for the user: single use, valid 5 minutes. Refused with `already_enrolled` if the user already has a passkey (section 8, "Users") |
| POST | `/passkeys/register/finish` | the browser's registration response (`id`, `rawId`, `response.clientDataJSON`, `response.attestationObject`, `response.transports`, `type`) → 201 `{credential_id: string, created_at: string}`. Verified with `py_webauthn`: type `webauthn.create`, the stored challenge (unused and unexpired), the origin and RP ID hash as in section 8, and the user-present and user-verified flags. Reasons: `challenge_expired`, `verification_failed`, `uv_required`, `credential_exists`, and `already_enrolled` if the user has a passkey by the time finish stores the credential (C21) |
| GET | `/passkeys` | the user's passkeys: `[{credential_id: string, transports: [string] \| null, created_at: string}]`, for `allowCredentials` |
| GET | `/health` | runs `SELECT 1` against Core's database. Reachable: 200 `{"status": "ok", "database": "reachable"}`. Unreachable: 503 `{"status": "error", "database": "unreachable"}`, within about 3 s (connect timeout and pool wait are both 3 s). No auth, no business data |

#### Response shapes

Every field shown is always present, except one whose name ends in `?`, which may be left out. `| null` marks a field that may be `null`. `int` is an integer, times are strings in the Conventions format, and amounts are cents.

**Error.** Every refusal Core decides:

```
{ "detail": { "reasons": [string], "field?": string, "allowed?": [string], "value?": any JSON value } }
```

`reasons` is always a list, with every failing reason where a route says so (`/register`), otherwise one. `field` and `allowed` appear only with `unknown_value`, and `field` and `value` only with `parse_invalid`. A body or query that fails FastAPI's validation is a 422 in FastAPI's default shape, `{"detail": [{"loc": [string | int], "msg": string, "type": string}]}`; the page tells the two apart by whether `detail` is a list. Status codes: 401 missing or unknown `X-Demo-User`; 404 not found, or another user's (D37); 409 the mandate, order or key is in a state that refuses the request; 422 the request's content is refused; 503 the LLM service or Stripe is unreachable.

**Mandate view** (`POST /intents`, `PATCH`, `/sign`, `/revoke`, `GET /intents`, and `mandate` in the detail):

```
{ "intent_id": string, "user_id": string, "raw_request": string,
  "mode": "autonomous" | "confirm",
  "slots": [ { "id": string,
               "hard": { "category": string | null, "color": [string] | null, "size": string | null,
                         "max_price": int | null, "qty": int },
               "soft": [ { "id": string, "text": string } ] } ],
  "max_total": int | null, "seller_allowlist": [string] | null, "expires_at": string,
  "status": "DRAFT" | "REGISTERED" | "APPROVED" | "FULFILLING" | "COMPLETED"
          | "COMPLETED_WITH_EXCEPTIONS" | "FAILED" | "REVOKED" | "EXPIRED",
  "signature": { "credential_id": string, "authenticator_data": string,
                 "client_data_json": string, "signature": string } | null,
  "checkout_hash": string | null, "created_at": string,
  "expired": bool, "watching": bool }
```

`expired` is as in `GET /intents`. `watching` is `true` when `status` is `APPROVED`, `expired` is `false`, and the latest run ended `no_match` or `blocked` (section 4), otherwise `false`. Both are computed on each read and never saved. `signature` is `null` until `APPROVED`.

**Intent detail** (`GET /intents/{id}`):

```
{ "mandate": mandate view,
  "latest_cart": cart | null,
  "verdict": verdict | null,
  "log": [log entry],
  "latest_run": run | null,
  "run_events": [run step],
  "order_id": string | null,
  "signing_options": request options | null,
  "cart_approval_options": request options | null }
```

`latest_cart` is section 2's cart, and `verdict` is section 3's verdict of that cart (`null` until it is checked). `log` is section 4's entries, oldest first. `run_events` is the latest run's steps in order, `[]` if there is no run. `order_id` is the order of the paid cart, `null` before checkout.

**Run:**

```
{ "run_id": string, "trigger": "user" | "price_drop",
  "state": "running" | "completed" | "failed",
  "outcome": "checked_out" | "awaiting_approval" | "blocked" | "no_match"
           | "checkout_failed" | "stopped" | null,
  "reason": string | null, "started_at": string, "ended_at": string | null }
```

`outcome` is set when `state` is `completed`, otherwise `null`. `reason` is `insufficient_funds` or `cart_changed` for `checkout_failed`, `expired` or `revoked` for `stopped`, `llm_unavailable` or `internal_error` for `failed`, otherwise `null`.

**Run step** (one agent step, accepted or rejected):

```
{ "run_id": string, "step": int, "proposal": object, "accepted": bool,
  "rejections": [object], "results": [product], "at": string }
```

`step` counts from 1. `proposal` is the agent's proposal as received (section 5, "Core ↔ LLM service"). It is untrusted model output: show its `kind` and `rationale` as text only. `rejections` is `[]` for an accepted step, otherwise the pick-rejection entries (`invalid_pick` included), `{"code": "unknown_kind"}`, or the `invalid_filters` entries of a rejected search (section 5, "Core ↔ LLM service"). `results` is the products an accepted search returned, after the leave-out (section 5, "Core ↔ LLM service", C23), `[]` otherwise.

**Request options** (`/register`, `signing_options`, `cart_approval_options`):

```
{ "challenge": string, "rpId": string,
  "allowCredentials": [ { "type": "public-key", "id": string, "transports?": [string] } ],
  "userVerification": "required", "timeout": int }
```

A passkey whose stored `transports` is `null` (`GET /passkeys`) appears in `allowCredentials` with `transports` left out, which WebAuthn allows; it is never sent as `null` or `[]`.

**Creation options** (`/passkeys/register/begin`):

```
{ "rp": { "id": string, "name": string },
  "user": { "id": string, "name": string, "displayName": string },
  "challenge": string,
  "pubKeyCredParams": [ { "type": "public-key", "alg": int } ],
  "excludeCredentials": [ { "type": "public-key", "id": string, "transports?": [string] } ],
  "authenticatorSelection": { "userVerification": "required" },
  "attestation": "none", "timeout": int }
```

Binary values (`challenge`, `user.id`, credential `id`) are base64url. `transports` in `excludeCredentials` follows the same rule as in `allowCredentials`. `alg` is `-7` (ES256) and `-257` (RS256).

**Product** (`/catalog/search`, `/catalog/products/{id}`):

```
{ "product_id": string, "prod_name": string, "category": string, "detail_desc": string,
  "seller_id": string,
  "variants": [ { "variant_id": string, "color": string, "size": string, "price": int } ] }
```

**Wallet** (`GET /wallet`, `/wallet/demo-funds`):

```
{ "balance": int, "escrow_held": int,
  "entries": [ { "entry_id": int, "account": string, "amount": int, "ref": int,
                 "kind": "credit" | "seed" | "hold" | "release" | "refund",
                 "order_id": string | null, "at": string } ] }
```

**Order view** (section 6; `GET /orders`, `/ship`, `/deliver`):

```
{ "order_id": string, "intent_id": string, "cart_hash": string, "amount": int,
  "escrow": "HELD" | "RELEASED" | "REFUNDED",
  "shipped_at": string | null, "delivered_at": string | null, "created_at": string,
  "status": mandate status, "mode": "autonomous" | "confirm",
  "seller_id": string, "seller_name": string,
  "items": [ { "slot": string, "product_id": string, "variant_id": string, "prod_name": string,
               "category": string, "color": string, "size": string, "qty": int,
               "unit_price": int, "image_url": string | null } ] }
```

`GET /orders/{id}` adds `"verdict": verdict` and `"log": [log entry]`.

**Collection result** (`POST /intents/collect`, C34 b):

```
{ "draft": chat draft, "status": "ready" | "needs_input" | "out_of_scope" | "confirm_switch",
  "confirmed_fields": [string], "missing_fields": [string], "reply": string }
```

`draft` has the chat draft's shape (the `/intents/collect` row), with `qty: int | null`. `status` is a dialogue state, never a mandate status. Core checks the answer's shape only and passes it on as the LLM service gave it; an answer of another shape, or with another `status`, is 503 `llm_unavailable`.

The chat draft's input rules are Core's, and the LLM service conforms to them (C34 b). Core refuses a body that breaks one with FastAPI's validation 422 and does not call the LLM service:

- `raw_request` is not blank;
- `current` has 0 to 3 slots, with unique, non-blank ids;
- each soft entry's `id` and `text` are not blank, and soft ids are unique within a slot;
- `color` is `null` or a non-empty list of non-blank names;
- `category`, when not `null`, is one of `Trousers`, `T-shirt`, `Dress`, and `size`, when not `null`, one of `XS`–`XL`;
- `qty`, `max_price` and `max_total` are `null` or 1 to 2^53 − 1;
- `confirmed_fields` has no repeats, and each path names a field of `current`: `max_total`, or `<slot id>.hard.<field>` for a slot of `current` and a field among `category`, `color`, `size`, `qty`, `max_price` (C34 d's path format).

Catalog colours, readiness and `missing_fields` are the LLM service's, since they depend on the catalog or the dialogue. A colour outside the catalog is not refused; the LLM service reports it in `missing_fields`.

#### Errors

Every route except `/health` and `/webhooks/stripe` can answer 401 `unknown_user`. Every route can answer FastAPI's validation 422. Every `{id}` route and `/catalog/products/{id}` can answer 404 `not_found`. On top of those:

| Route | Status: reasons |
|---|---|
| `POST /intents`, `POST /intents/parse`, `POST /intents/collect` | 503: `llm_unavailable` |
| `POST /intents` | 422: `unknown_value`, when the parse gives a `color` or `size` outside the catalog, with `field` and `allowed` as for `PATCH`; `parse_invalid`, when the LLM service's parse breaks a mandate rule (section 1) other than the catalog vocabulary. `field` is the path of the first broken rule, keys joined by dots and list positions in brackets (`slots`, `slots[0].hard.max_price`), and `value` is the parsed value found there (`0`, or the whole `slots` list). Nothing is stored |
| `PATCH /intents/{id}` | 409: `not_draft`, `expired`. 422: `expires_too_soon`, `expires_too_late`, `unknown_value` (a `color` or `size` outside the catalog) |
| `POST /intents/{id}/register` | 409: `not_allowed`, `terminal_state`, `expired`. 422: every failing one of `unbounded`, `expires_too_soon`, `expires_too_late`, in that order |
| `POST /intents/{id}/sign` | 409: `not_allowed`, `terminal_state`, `expired`. 422: `verification_failed`, `uv_required`, `wrong_user`, `sign_count_regressed` |
| `POST /intents/{id}/run` | 409: `run_in_progress`, `not_allowed`, `terminal_state`, `expired` |
| `POST /intents/{id}/approve-cart` | 409: `not_allowed` (not confirm mode or not `APPROVED`), `terminal_state`, `expired`, `no_cart`, `verdict_fail`, `cart_changed`, `insufficient_funds`, `idempotency_key_reused`. 422: `verification_failed`, `uv_required`, `wrong_user`, `sign_count_regressed` |
| `POST /intents/{id}/revoke` | 409: `terminal_state`, `already_shipped` |
| `GET /catalog/search` | 422: `unknown_value` (`color`) |
| `POST /wallet/topup` | 503: `stripe_unavailable` |
| `POST /wallet/demo-funds` | 409: `idempotency_key_reused` |
| `POST /orders/{id}/ship` | 409: `already_shipped`, `not_held` |
| `POST /orders/{id}/deliver` | 409: `not_shipped`, `not_held` |
| `POST /demo/variants/{variant_id}/price` | (only the common ones) |
| `POST /passkeys/register/begin` | 409: `already_enrolled` |
| `POST /passkeys/register/finish` | 409: `already_enrolled`, `credential_exists`. 422: `challenge_expired`, `verification_failed`, `uv_required` |

`POST /intents/collect` answers 401 `unknown_user` and FastAPI's validation 422 like any route; its 422 covers the chat draft's input rules (the Collection result, above).

409 `expired` means the request found `expires_at` passed and Core has moved the mandate to `EXPIRED` (D16); `/revoke` is the exception and returns 200 (above). `not_held` means the order's escrow is already released or refunded.

#### Idempotency

`/approve-cart` and `/wallet/demo-funds` take an `Idempotency-Key` header: 1 to 255 printable ASCII characters, scoped to the caller. The frontend sends a fresh UUID per user action, and the same one on a retry. A repeat with the same key and the same request returns the first response (status and body) and does nothing again; the same key with a different request is 409 `idempotency_key_reused`. Without the header Core makes a fresh key, so a retry runs again: `/approve-cart` then fails on state (409 `not_allowed`), and `/wallet/demo-funds` credits twice. `/run` takes no key (see its row). One key space per caller covers both routes, so a key used on `/approve-cart` is spent for `/wallet/demo-funds` too. Demo funds hands the ledger a one-to-one key made from (user_id, key), so two users' keys never meet in the ledger and section 6's different-wallet refusal cannot arise for demo funds; the caller's own key space is unchanged (C30).

#### Events stream

`GET /intents/{id}/events` sends `text/event-stream`. Every event has an `id:` line, an `event:` line and one `data:` line of JSON. The `id` is a decimal integer that increases across all of the mandate's runs.

| Event | When | `data` |
|---|---|---|
| `run.started` | a run begins | `{run_id: string, intent_id: string, trigger: "user" \| "price_drop", at: string}` |
| `agent.step` | an agent step is logged, accepted or rejected | a run step (above) |
| `check.done` | the cart is priced and checked | `{run_id: string, cart_hash: string, overall: "pass" \| "fail" \| "exception", at: string}` |
| `run.completed` | the run ended with an outcome | `{run_id: string, outcome: string, reason: string \| null, status: mandate status, order_id: string \| null, at: string}` |
| `run.failed` | the run stopped on an error | `{run_id: string, reason: "llm_unavailable" \| "internal_error", at: string}` |

- **On connect**, Core sends every stored event of the mandate whose `id` is greater than the `Last-Event-ID` header. Without that header, or with one that is not a decimal integer, it sends every event of the latest run. Then it sends new events as they happen. Events are stored with the run (D15), so a dropped connection loses nothing.
- **Closing.** The stream stays open while a run is in progress or the mandate is watching, with a comment line `: keep-alive` every 15 s. Core closes it once neither holds: after a run's `run.completed` or `run.failed`, unless the mandate is left watching. A watching mandate's stream carries the next run's events when a price drop starts one.
- **`run.started`** is written when the run starts executing, not when the run is stored. A `price_drop` run waiting for the worker therefore has no events yet, and the stream shows nothing for it until the worker picks it up (C28 j).
- **Caching.** The stream answers with `Cache-Control: no-cache`, so neither the browser nor the dev proxy caches or holds it back (C29).
- **After a drop**, the page reconnects with `Last-Event-ID`, or reads `GET /intents/{id}`, whose `latest_run` and `run_events` hold the same facts. A dropped stream never means a failed payment, and the page never re-sends `/run` or `/approve-cart` because of one.

The OpenAPI spec FastAPI generates is the source of truth once code exists; this table is the plan it must match. The frontend generates its TypeScript types from it.

### Core ↔ LLM service

Calls go one way: Core → LLM service. The LLM service holds no data and no credentials, and never calls Core (D5, D6). Core runs the agent loop (D6, D7).

| Method | Path | In | Out |
|---|---|---|---|
| POST | `/parse` | `{raw_request, current?}` | `{slots, max_total, reply?}` |
| POST | `/parse` (collect mode) | `{mode: "collect", raw_request, current, confirmed_fields, pending_switch, catalog_options: {categories, colors, sizes}}` | the Collection result (section 5) |
| POST | `/agent/step` | `{slots, max_total, seller_allowlist, history: [{proposal, results, rejections}]}` | one proposal (below) |
| POST | `/judge` | `{soft: [...], product: {product_id, prod_name, detail_desc, ...text fields}}` | `[{constraint_id, result, quote, source_field, model}]` |

Core calls `/judge` once per cart item, with the `soft` list of that item's slot.

- Each `/judge` row carries `model`, a string: the model that answered that row (C28 f). It is per row, not per response, so a fallback model on one constraint is recorded right. A row without a string `model` fails Core's shape check; the call then counts as an LLM failure, and every soft row of that item is `exception` (section 3, "Fail closed").

`/parse` (C19): `current` is `{slots, max_total}` in the mandate's shape, the draft being edited. Core sends it exactly as `POST /intents/parse` received it, and leaves the key out otherwise; `POST /intents` never sends it. `reply` is a string for the chat, or `null` or left out when the service has none; Core passes it on as `null`.

`/parse` in collect mode (C34 a, b): `POST /intents/collect` sends `mode: "collect"`, its own validated body as received (`current` may be `null`), and `catalog_options`, read from the same source as `GET /catalog/options`. The options are vocabulary, not stock: the LLM service uses them to turn a vague colour into catalog colours, and never calls Core for them. Only the collect call sends them; the `/parse` calls behind `POST /intents` and `POST /intents/parse` send none. A non-2xx status, a body that is not JSON, or one that does not fit the Collection result makes `POST /intents/collect` answer 503 `llm_unavailable`; Core never retries and never fabricates a draft.

An agent-step proposal is one of exactly two kinds:

```json
{ "kind": "search", "filters": { "q": "joggers", "category": "Trousers", "color": "Dark Blue", "size": "M", "max_price": 6000 }, "rationale": "..." }
{ "kind": "pick", "items": [ { "slot": "slot1", "variant_id": "var_0525500003_M", "qty": 1 } ], "rationale": "..." }
```

- Core runs a `search` itself, with the same search as `GET /catalog/search` (the same filters, ranking and 20-product cap) except for the leave-out below, and logs the proposal with `actor: agent`. Every step, accepted or rejected, goes back to the agent in `history` on the next call, as `{proposal, results, rejections}` (C28 h): `proposal` as received, `results` the products an accepted search returned (`[]` otherwise), and `rejections` the same list the step's `agent.step` event carries (`[]` for an accepted step). A search takes one `color`; the agent searches one colour at a time (or none), and the rule engine checks the slot's colour list.
- **Leave-out (C23).** Every run of a mandate, whatever its trigger, leaves out of the agent's search results each product that failed one of its own rows in an earlier run of that mandate. Its own rows are `<slot>.hard.category` and the `<slot>.soft.*` rows, with `result: fail`, in any stored cart of the mandate. Rows about the variant or the price (`hard.color`, `hard.size`, `hard.max_price`) and the cart-wide rows (`max_total`, `seller_allowlist`) never leave a product out, and neither does an `exception` row. A product whose rows were only `exception` stays in. The reason: a price fail would hide a product for good, when the price is what a watch waits on; and colour and size belong to a variant, so hiding the product would hide its right variant too. Core reads the products to leave out once, before the run's first step. They apply to every search of that run, whatever slot it is for. They are left out inside the search, before the ranking and the 20-product cap. So a left-out product takes no result slot, and the search still returns up to 20 others. The step's `results`, in `history` and in its `agent.step` event, are what the agent was sent. A left-out product is not in them. A `pick` of a left-out product is not rejected, and it has no rejection code: Core prices and checks it like any other pick. GET `/catalog/search` leaves nothing out.
- A `pick` covers the whole cart: one item per slot. Core checks it before pricing or hashing anything. A pick that fails is not executed: Core logs it as rejected and sends back every failing reason, not only the first, in this fixed order:
  1. `unknown_variant`: an item's `variant_id` is not in the catalog. One entry per item.
  2. `unknown_slot`: an item names a slot the mandate does not have. One entry per item.
  3. `duplicate_slot`: two or more items name the same slot. One entry per slot.
  4. `unfilled_slot`: a slot no item fills (the cart is all-or-nothing). One entry per slot.
  5. `qty_mismatch`: an item's `qty` differs from its slot's `qty`. One entry per item; not checked for an item with an unknown slot.
  6. `mixed_sellers`: the items' variants come from more than one seller. One entry, naming the sellers as a set.

  Entries are `{"code": ..., "item": <position in the pick, from 0>}`, `{"code": ..., "slot": "slot2"}` or `{"code": "mixed_sellers", "sellers": [...]}`. Within one code, item entries follow the item's position in the pick and slot entries follow the slot's position in the mandate.
- A `search` whose `filters` fail Core's checks is not executed (C28 g): an unknown filter key, a `category` outside the vocabulary, a `color` no variant has, a `max_price` that is not an integer of 0 or more, a `q`, `size` or `color` that is not a string or `null` (C33 b). `max_price` must be a JSON integer: `"6000"`, `6000.0` and `true` all fail, though GET `/catalog/search` reads its query string as text and takes `max_price=6000` (C33 c). Core logs it as rejected with one `{"code": "invalid_filters", "field": <filter key>}` entry per failing key, with `"field": "filters"` when no key applies (`filters` missing or not an object), and asks again, as for `unknown_kind`. Several entries come by key in code-point order (`alpha`, `category`, `max_price`, `zeta`), not in the order received (C33 a). Core checks `color` only once the other keys pass, so a corrected search can still be rejected for its colour. A `size` is not checked: as in GET `/catalog/search`, one outside `XS`–`XL` (`"XXL"`, `"m"`) matches nothing, so the search is accepted with `results: []` and counts as a step; the agent should search with its slot's `hard.size` (C33 d).
- A `pick` whose shape is malformed is not executed (C28 g): `items` missing or not a list, or an item that is not `{slot, variant_id, qty}` with strings and an integer and no other keys. Core logs it as rejected and asks again, as for `unknown_kind`, without running the checks above. The entries are `{"code": "invalid_pick", "item": <position in the pick, from 0>}`, one per malformed item in item order, or one `{"code": "invalid_pick"}` when `items` itself is missing or not a list. An empty `items` list is not malformed: it gets one `unfilled_slot` entry per slot.
- The agent picks only from products whose `seller_id` is in the mandate's `seller_allowlist` (when it is not `null`): `/catalog/search` has no seller filter, so a pick from another store would end the run `blocked` on the seller row (C32 e).
- Any other `kind` is not executed; Core logs it as rejected with `{"code": "unknown_kind"}` and asks again.
- At most 12 steps. Rejected picks, rejected searches and rejected kinds count as steps. If no accepted `pick` arrives, the run ends with outcome `no_match` and the mandate stays `APPROVED` and watches for a price drop (section 4). Core logs the last rejection reasons so the user sees why.

## 6. Order and ledger

```json
{ "order_id": "ord_51", "intent_id": "int_7f3a", "cart_hash": "sha256:9c1e...", "amount": 4999,
  "escrow": "HELD", "shipped_at": null, "delivered_at": null, "created_at": "2026-10-10T08:02:12Z" }
```

- `escrow`: `HELD` → `RELEASED` (to the seller) | `REFUNDED` (to the buyer's wallet).
- `created_at` is the checkout time.
- **Order view** (`GET /orders`, `GET /orders/{id}`): the order above plus `status` and `mode` (from its mandate, `status` as stored), `seller_id`, `seller_name`, and `items: [{slot, product_id, variant_id, prod_name, category, color, size, qty, unit_price, image_url}]`, one per cart item in cart order, as they were at checkout. `image_url` is `null` until catalog images are imported. The view never changes when the catalog does (D38).

```json
{ "order_id": "ord_51", "intent_id": "int_7f3a", "cart_hash": "sha256:9c1e...", "amount": 4999,
  "escrow": "HELD", "shipped_at": null, "delivered_at": null, "created_at": "2026-10-10T08:02:12Z",
  "status": "FULFILLING", "mode": "autonomous", "seller_id": "sel_03", "seller_name": "...",
  "items": [ { "slot": "slot1", "product_id": "prd_0525500", "variant_id": "var_0525500003_M",
               "prod_name": "...", "category": "Trousers", "color": "Dark Blue", "size": "M", "qty": 1, "unit_price": 4999,
               "image_url": null } ] }
```

- The ledger is append-only. Each entry is `{entry_id, account, amount, ref, at}`, and balances are sums. `ref` is the transfer the entry belongs to; each transfer has a `kind` (`credit` for a Stripe top-up, `seed`, `hold`, `release`, `refund`) and, for the last three, an `order_id`. `GET /wallet` returns both with each entry (section 5). Accounts: `wallet:<usr>`, `escrow`, `seller:<sel>`, `stripe_in`, `seed`. A Stripe top-up is `stripe_in → wallet`; a demo top-up (`/wallet/demo-funds`) is `seed → wallet`; checkout is `wallet → escrow`; release is `escrow → seller`; refund is `escrow → wallet`. Stripe top-ups and demo top-ups share one idempotency-key space: replaying a key with a different kind, wallet or amount is refused (`idempotency_key_reused`). Demo funds writes its ledger key as a one-to-one key made from (user_id, the caller's key), so the different-wallet case never arises for it (C30). Every transfer's two entries sum to 0, so all entries sum to 0, with `stripe_in` and `seed` carrying the negative side.

## 7. Traps and eval cases

Planted near-misses are both seed data and the eval's correct answers, so their format is shared too.

```json
{ "trap_id": "trp_012", "product_id": "prd_9000012", "copied_from": "prd_0525500",
  "changed_field": "detail_desc", "original_sha256": "<hex>",
  "edit": { "start": 31, "end": 37, "text": "polyester" },
  "violates": ["cotton"], "generator_model": "<model id>" }
```

```json
{ "case_id": "case_031", "raw_request": "navy cotton joggers, size M, under $60, relaxed fit",
  "difficulty": "multi_soft", "correct_product_ids": ["prd_0525500"], "trap_product_ids": ["prd_9000012"] }
```

- Traps are generated by a different model family from the judge, so the judge is not grading text in its own phrasing.
- **No H&M text in the committed trap file** (D18). It holds only the generated words. At import, the original text is the `changed_field` of the `articles.csv` row with the lowest `article_id` whose product is `copied_from`; the import checks it against `original_sha256` (hex sha256 of its UTF-8 bytes) and fails on a mismatch rather than planting a garbled trap. The planted text is that original with characters `[start, end)` (Unicode code points, from 0) replaced by `edit.text`.
- `difficulty` [open]: proposal `single_hard` | `multi_hard` | `single_soft` | `multi_soft`.

## 8. Passkey credentials

What Core stores for each registered passkey. Only Core sees this record; the frontend sees `credential_id` and `transports` (section 5).

```json
{ "credential_id": "<base64url>", "user_id": "usr_01", "public_key": "<base64url COSE key>",
  "sign_count": 0, "transports": ["internal", "hybrid"], "created_at": "2026-10-14T08:00:00Z" }
```

- `credential_id` is the primary key, unique across all users (a duplicate is `credential_exists`). `public_key` is the COSE key exactly as the authenticator sent it, stored as bytes and shown base64url. `transports` is optional, a hint for `allowCredentials`.
- **Never deleted.** A mandate's `signature` and an approval record (section 4) must stay re-verifiable in a dispute, which needs the public key that made them.
- **RP ID and origin.** RP ID `localhost`, allowed origin `http://localhost:5173` (D20). Set in Core's settings as `WEBAUTHN_RP_ID`, `WEBAUTHN_RP_NAME` and `WEBAUTHN_ORIGINS` (a comma-separated list), with these as defaults. Open the app at `http://localhost:5173`, never `127.0.0.1`: an IP address cannot be an RP ID. Any other origin used for the demo (`vite preview` on 4173, a built bundle) must be added to `WEBAUTHN_ORIGINS`. Register passkeys on the demo laptop, against its own database: each machine's Core stores its own credentials (D34), and a key made with Windows Hello or Touch ID also stays on that device.
- **Verification.** User verification is required for registration, `/sign` and `/approve-cart`. On every assertion Core checks: type `webauthn.get`; the challenge equals the digest Core recomputes from stored data (never a value the client sends); the origin is in `WEBAUTHN_ORIGINS`; the RP ID hash matches `WEBAUTHN_RP_ID`; the user-present and user-verified flags are set; the signature verifies against the stored public key; the credential belongs to the mandate's `user_id`. Sign count: if the stored and received counts are both 0, accept (synced passkeys always report 0); otherwise the received count must be higher than the stored one. A passing check stores the new count. Reasons: `verification_failed`, `uv_required`, `wrong_user`, `sign_count_regressed`.
- **Users.** Core seeds the demo users; the frontend picks one with `X-Demo-User` (section 5). A user may enrol one passkey: `register/begin` refuses a user who has one (`already_enrolled`), so after enrolment, picking a user's name no longer lets anyone sign for them. To start over, reset the database. Demo limits: anyone can enrol a user who has no passkey yet; the switcher does not authenticate. The simulator routes `/orders/{id}/ship` and `/orders/{id}/deliver` are open to any user, and `deliver` with `matches: true` releases escrow to the seller (D37).

## Open before the freeze

**The freeze is Wed 2026-10-21.** From then, what the frontend sees (routes, request and response fields, mandate states, error statuses and reasons) changes only by addition: a new optional field at most, never a rename, a removal, or a change of type or meaning (D39). Every item still [open] below is not frontend-facing: Core-to-LLM shapes, data generation and the demo laptop setup.

- [done] Auth: a demo user switcher (`X-Demo-User`); the passkey is for signing, not login (section 5, section 8, D27).
- [done] Size set: H&M has no sizes; the generated layer gives Trousers, T-shirt and Dress one set, `XS`, `S`, `M`, `L`, `XL`, and `hard.size` must be one of them (section 1, D29).
- [cut] C8's size half: a height/weight size chart. The user picks a size from `XS`–`XL` directly; `/parse` does not convert height or weight (D32).
- [done] Mandate expiry: 24 h from creation by default, set by Core; the user may change it while `DRAFT`, within 1 h to 30 d (section 1, D28).
- [done] Who sets `seller_allowlist`: `PATCH` while `DRAFT`, with the section 1 rules (section 5, D35).
- [done] `COMPLETED_WITH_EXCEPTIONS`: approving the cart with the passkey while its exceptions are shown is the acceptance; there is no separate "accept exception" step (section 4, D33).
- [open] Which judge model, and which family generates traps.
- [done] Money model: wallet + own ledger (D11, D12), team agreed 9 Oct. A card hold per order (as in the frontend prototype) is not used.
- [done] C7, several items from one seller per cart: 1 to 3 slots, each with its own `hard` and `soft`; a mandate-level `max_total` and a required spending ceiling; one item per slot, from one seller; pick rejections; step cap 12 (sections 1–5, D25). Several sellers per cart stays out of scope.
- [done] C8, colour half: `color` is a signed list of exact catalog colours, and vague colours are expanded before signing; set-valued lists are sorted by Core (Conventions, section 1, D26). The size half is cut (D32). A style ("K-pop look") is never checked; the agent turns it into concrete fit words the user approves.
- [done] Passkey registration endpoints: `/passkeys/register/begin` and `/finish`, separate from `/intents/{id}/register`, which moves the mandate (section 5, D27).
- [done] Stored passkey credential shape (section 8, D27).
- [done] Passkey relying-party ID and allowed origin: `localhost`, `http://localhost:5173`, from Core's settings (section 8, D27).
- [done] Passkey user verification: required everywhere (section 8, D27).
- [done] Where `user_id` comes from: the `X-Demo-User` header, never a request body (section 5, D27).
- [done] How the events stream names its user: the frontend reads it with `fetch`, which carries `X-Demo-User`; `EventSource` is not used, so no query parameter or cookie. D37's ownership rule applies to it like any `/intents/{id}` route (section 5, D38).
- [done] Events stream: five named events with JSON payloads, a per-mandate counter as event ID, replay after `Last-Event-ID`, keep-alive, and closing rules (section 5, "Events stream", D39).
- [done] Price trigger: a run with no match, or a blocked one (C22, D40), leaves the mandate `APPROVED` and watching; a price drop re-runs it; it still expires at `expires_at`; the demo control is `POST /demo/variants/{variant_id}/price` (sections 4 and 5, D39).
- [done] Idempotency header: `Idempotency-Key` on `/approve-cart` and `/wallet/demo-funds`; `/run` takes none and refuses a second run while one is in progress (section 5, D39).
- [done] Every frontend-facing route has a typed response and its errors, with one error body (section 5, "Response shapes" and "Errors", D39).
- [done] Intent detail wrapper, with the latest run and its steps (section 5, D39).
- [done] The frontend sends the slots format with one slot; there is no separate one-item body (section 5, D39).
- [done] `POST /intents/parse` for the frontend's multi-turn brief, stateless (section 5, D39).
- [done] `/passkeys/register/finish` also refuses with 409 `already_enrolled` (C21, section 5).
- [done] `POST /intents` refuses a parse that breaks a mandate rule with 422 `parse_invalid`, naming its `field` and `value` (section 5, "Response shapes" and "Errors").
- [done] A soft row that is `exception` because the LLM service failed has `evidence` `{"quote": null, "source_field": null}` and `"model": null` (section 3).
- [done] Confirm mode cannot approve a cart whose check failed (section 4, D39).
- [done] Catalog search results, from the catalog search proposal (C15; section 5, D39).
- [done] A ceiling below 1 and an `expires_at` outside the years 1000–9999 are 422s on write (C17, C18; section 1, D39).
- [done] `POST /intents/collect` for the frontend's chat: the unsigned chat draft with a nullable quantity, on a new opt-in route, leaving `POST /intents/parse` unchanged (section 5, C34 c). A new opt-in route counts as an addition under the freeze (D41, proposed for team review).
- [done] Setup host route fixed and verified 2026-10-19: `make env` generates a private database password; `compose.yaml` has no password fallback and publishes only the frontend. Live LLM probes cannot reach `db:5432`, `host.docker.internal:5434` or `host.docker.internal:8000`. Backend host ports require the explicit `compose.native.yaml` override, for native development only. Core and LLM still share their HTTP network; this closes the tested host-port route, not a one-way Core/LLM firewall. Existing volumes upgrade through `make db-password` without deleting data. See [setup](setup.md) (D34).
