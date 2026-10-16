# Contracts

The shapes every part of the system agrees on. Frontend, Core and the LLM service each build against this file; a change here is a team decision, not a local edit. Status: **DRAFT for team review**. Items marked [open] need a decision before the freeze.

## Conventions

- **Money** is an integer in cents, with currency `SGD`. `4999` = $49.99. Never floats.
- **Times** are ISO 8601 in UTC (`2026-10-10T08:00:00Z`). Every time inside a hashed or signed payload is written exactly `YYYY-MM-DDTHH:MM:SSZ`: second precision, literal `Z` (not `.000Z`, not `+00:00`). The same moment written another way hashes differently, so Core keeps a signed payload's strings exactly as signed, or renders times with one shared formatter.
- **IDs** are prefixed strings: `int_` intent, `usr_` user, `prd_` product, `var_` variant, `sel_` seller, `ord_` order. Products keep the H&M article/product code inside the ID (`prd_0525500`, `var_0525500003_M`).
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
- `max_price` is per unit: an item passes if `unit_price <= max_price`. The whole cart is limited by `max_total`: `cart.total <= max_total`, where `cart.total` is the sum of `unit_price × qty`.
- **Spending ceiling:** every signed mandate has one. `max_total` may be `null` only if every slot has a `max_price` ("under $60 each" is bounded by the sum of `max_price × qty`). A draft may be unbounded while the user edits it; `POST /intents/{id}/register` rejects it with reason `unbounded`, so it can never be signed.
- `soft` constraints are anything without a structured catalog field (material, care, fit, style). These go to the LLM judge. Soft ids are unique within their slot.
- **What gets signed:** the passkey challenge is the raw 32-byte digest `sha256(canonical({intent_id, user_id, mode, slots, max_total, seller_allowlist, expires_at}))` (see Conventions). `status`, `signature` and `checkout_hash` are excluded, because they change after signing.
- `seller_allowlist`: `null` = any seller; otherwise a non-empty set of `seller_id`s (see Conventions), checked against the cart's one seller. An empty list is invalid (422), the same as an empty `color` list: `[]` sent to mean "no filter" would sign a mandate no cart can fill.
- `expires_at` defaults to `created_at` + 24 hours, set by Core when `POST /intents` creates the mandate. The user may change it while `DRAFT` through `PATCH`; `/parse` and `POST /intents` never set it.
  - **Input:** an RFC 3339 timestamp with an explicit offset (`2026-10-20T18:00:00+08:00`, `2026-10-20T10:00:00.000Z`). Core converts it to UTC, drops fractional seconds (never lengthening the permission) and stores it as `YYYY-MM-DDTHH:MM:SSZ` (see Conventions), never the client's string. A timestamp without an offset, or `null`, is a 422.
  - **Range:** `now + 1 h <= expires_at <= now + 30 d`, where `now` is the time of the check. Checked by `PATCH` when it receives `expires_at`, and again by `POST /intents/{id}/register`, since a draft can sit until a value valid at `PATCH` is not (and the default is checked nowhere else). Reasons: `expires_too_soon`, `expires_too_late`. Not checked at `/sign`: a `REGISTERED` mandate cannot be edited. An `expires_at` already passed moves the mandate to `EXPIRED` instead (section 4).
  - It is a signed field, so it is fixed before signing.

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
      "evidence": { "field": "item.unit_price", "value": 4999 } },
    { "constraint": "slot1.soft.s2", "result": "fail", "actor": "llm_judge",
      "evidence": { "quote": "Slim-fit joggers", "source_field": "detail_desc" },
      "model": "<model id>" }
  ],
  "checked_at": "2026-10-10T08:02:11Z"
}
```

- `constraint` names the slot it checks: `slot1.hard.size`, `slot1.soft.s2`, so the review screen can show which item failed. The cart-wide budget is `max_total` (evidence `cart.total`), present only when `max_total` is not `null`. `qty` has no verdict row: a quantity that differs from its slot's is rejected before the check (section 5).
- `result` per constraint: `pass` | `fail` | `exception` (cannot tell; the user decides by approving or rejecting the cart).
- `overall`: any `fail` → `fail`; otherwise any `exception` → `exception`; otherwise `pass`.
- **Quote guard (enforced in Core):** a judge verdict whose `quote` is not an exact substring of the named product field is downgraded to `exception`. The judge cannot pass or fail anything on evidence that is not in the listing.
- **Fail closed:** if the LLM service errors or times out, the affected soft constraints are `exception`, never `pass`.
- `actor` values: `user` | `agent` | `rule_engine` | `llm_judge` | `platform_ops`. The same set is used in the lifecycle log.

## 4. Lifecycle

States: `DRAFT → REGISTERED → APPROVED → FULFILLING → COMPLETED | COMPLETED_WITH_EXCEPTIONS | FAILED | REVOKED | EXPIRED`.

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
- **Checkout is one database transaction:** the cart hash equals `checkout_hash`, then the verdict check (autonomous: a verdict with `overall = pass` whose `intent_id` matches the mandate and whose `cart_hash` matches the cart being paid for; confirm: a stored approval record whose `intent_id` matches the mandate and whose `cart_hash` matches the cart being paid for), then the mandate moves APPROVED → FULFILLING, then the wallet is debited into escrow. All of it happens or none of it does.
- **Approval record** (confirm mode), read by the confirm branch above:

```json
{ "intent_id": "int_7f3a", "cart_hash": "sha256:9c1e...", "credential_id": "...",
  "assertion": { "authenticator_data": "...", "client_data_json": "...", "signature": "..." },
  "approved_at": "2026-10-10T08:05:00Z" }
```

  Written only by `/approve-cart`, and only after the assertion is verified. The raw assertion is kept so the approval can be re-verified later, the same as the mandate's `signature` (section 1).
- Every transition writes a log entry:

```json
{ "intent_id": "int_7f3a", "from": "APPROVED", "to": "FULFILLING", "actor": "platform_ops",
  "reason": "autonomous checkout, verdict pass", "at": "2026-10-10T08:02:12Z" }
```

## 5. Endpoints

### Frontend ↔ Core

**Who is calling.** Every request except `/health` and `/webhooks/stripe` carries `X-Demo-User: <user_id>`, set by the frontend's demo user switcher. A missing or unknown user is a 401. `user_id` is never read from a request body: `POST /intents` stamps it from the header, and the passkey routes use it. This picks a user; it does not prove who the user is (section 8, "Users"). Every `/intents/{id}` route answers only for a mandate whose `user_id` is the caller's; for anyone else's it returns 404, the same as a mandate that does not exist, so the response does not reveal that it exists. `GET /orders/{id}`, and any dispute route a user can call, follow the same rule for an order whose mandate is another user's, and `GET /orders` lists only orders whose mandate is the caller's. `/wallet`, `/wallet/topup` and `/wallet/demo-funds` act only on the caller's wallet. `/orders/{id}/ship` and `/orders/{id}/deliver` are demo simulator routes and stay open to any user (section 8, "Users"; D37).

| Method | Path | Does |
|---|---|---|
| POST | `/intents` | `{raw_request, mode}` → mandate in `DRAFT` (Core calls `/parse`; Core sets `user_id` from the header and the default `expires_at` = `created_at` + 24 h) |
| PATCH | `/intents/{id}` | edit `slots` / `max_total` / `seller_allowlist` / `expires_at` while `DRAFT` (1 to 3 slots; `seller_allowlist` is `null` for any seller or a non-empty set, and `[]` is a 422, section 1; Core sorts and dedupes set-valued fields, see Conventions). `expires_at` input, rendering and range as in section 1; out of range is a 422 with `expires_too_soon` or `expires_too_late`. Returns the mandate as stored |
| POST | `/intents/{id}/register` | → `REGISTERED`; returns the WebAuthn request options: `challenge` (the raw 32-byte digest of section 1, base64url), `rpId`, `allowCredentials` (the user's passkeys, with `transports`), `userVerification: "required"`, `timeout`. Rejects with every failing reason, in this order: `unbounded` (no spending ceiling), then `expires_too_soon` or `expires_too_late` (section 1); the mandate stays `DRAFT`. An `expires_at` already passed moves it to `EXPIRED` (section 4) |
| POST | `/intents/{id}/sign` | passkey assertion `{credential_id, authenticator_data, client_data_json, signature}` → `APPROVED`. Core recomputes the challenge from the stored mandate and runs the checks in section 8 ("Verification"); `credential_id` must belong to the mandate's `user_id` |
| POST | `/intents/{id}/run` | starts the agent → check → (autonomous) checkout |
| GET | `/intents/{id}/events` | live progress stream (server-sent events) for the agent screen. Read with `fetch`, which sends `X-Demo-User` like any other request; the browser's `EventSource` cannot, so it is not used, and there is no query parameter or cookie. D37's rule applies as for every `/intents/{id}` route: another user's mandate is a 404. Event format [open] |
| GET | `/intents` | the mandates of the user in `X-Demo-User`, never another user's: `[mandate]`, each in the section 1 shape plus a read-only `expired` (no cart, verdict or log; those come from `GET /intents/{id}`), newest `created_at` first, no paging. `status` is as stored: a mandate whose `expires_at` has passed keeps its status until a transition moves it to `EXPIRED` (D16). `expired` is computed by Core on each read and never saved: `true` when `now >= expires_at` and `status` is `DRAFT`, `REGISTERED` or `APPROVED` (D22), otherwise `false`. The page shows it and does no time comparison of its own (D36) |
| GET | `/intents/{id}` | mandate + latest cart + verdict + log. The mandate carries the same read-only `expired` as `GET /intents`: computed by Core on each read and never saved, `true` when `now >= expires_at` and `status` is `DRAFT`, `REGISTERED` or `APPROVED` (D22), otherwise `false`. The page shows it and does no time comparison of its own (D36). It also carries two fields, both always present and at most one non-null, rebuilt from stored data on each read (Core stores no challenge for mandates): `signing_options` when `status` is `REGISTERED`, so a reload can resume signing; `cart_approval_options` when the mandate is in confirm mode, `APPROVED`, and its latest cart has no approval record yet. Each holds the same fields `/register` returns (`challenge`, `rpId`, `allowCredentials`, `userVerification: "required"`, `timeout`). `signing_options.challenge` is the digest of section 1; `cart_approval_options.challenge` is the cart hash as the raw 32-byte digest, the value `/approve-cart` checks. Both are `null` when `expired` is `true` (D38) |
| POST | `/intents/{id}/approve-cart` | confirm mode: verifies the passkey assertion over the cart hash, writes the approval record and `checkout_hash`, then runs checkout. Checks before writing: the mandate is in confirm mode and `APPROVED`; `credential_id` belongs to the mandate's `user_id` (any of the user's passkeys, not necessarily the one that signed the mandate); the challenge is the cart hash as the raw 32-byte digest, not the `"sha256:<hex>"` text; the assertion passes the checks in section 8 ("Verification"), including user verification. Accepts an idempotency key (D13) |
| POST | `/intents/{id}/revoke` | revoke (rules in section 4). If `expires_at` has passed but the stored status hasn't caught up, returns 200 with the new status `EXPIRED`, not an error: no payment can happen, which is what the user wanted. Core persists and logs the move to `EXPIRED` with actor `platform_ops` (not `REVOKED` by the user, since time ran out first); the frontend shows "this request had already expired" |
| GET | `/catalog/search` | `q, category, color, size, max_price` → products with variants |
| GET | `/catalog/products/{id}` | one product: `{product_id, prod_name, category, detail_desc, seller_id, variants: [{variant_id, color, size, price}]}`, with every in-stock variant (`variants` is `[]` if none is in stock); stock is not exposed. An unknown `product_id` is a 404 |
| GET | `/catalog/sellers` | `{sellers: [{seller_id, name}]}`: every seller, ordered by `seller_id` |
| GET | `/catalog/options` | `{categories, colors, sizes}`, the values Core checks against: `categories` = D24's three in that order (`Trousers`, `T-shirt`, `Dress`); `colors` = every colour any variant has, in stock or not, sorted (the same list a colour 422 gives as `allowed`); `sizes` = `XS`, `S`, `M`, `L`, `XL` (D29) |
| GET | `/wallet` | the caller's wallet: `{balance, escrow_held, entries}`. `balance` is the sum of `wallet:<caller>` entries; `escrow_held` is the sum of `amount` over the caller's orders whose `escrow` is `HELD` (section 6), 0 if none; `entries` are the caller's wallet-account entries in the section 6 entry shape. Both sums are computed on read, never stored (D12) |
| POST | `/wallet/topup` | `{amount}` → Stripe `client_secret` |
| POST | `/wallet/demo-funds` | demo only, always on: `{amount}` (integer cents, `1 <= amount <= 100000`, otherwise 422) → credits the caller's wallet from the `seed` account (section 6), no Stripe. Accepts the same idempotency key as `/approve-cart` (D13; header name [open]); without one, Core makes a fresh key, so a retried request credits twice. Returns the caller's wallet in the `GET /wallet` shape (D38) |
| POST | `/webhooks/stripe` | Stripe only; signature-checked, duplicate-safe |
| GET | `/orders` | the orders whose mandate's `user_id` is the caller's, never another user's (D37): `{orders: [order view]}` (section 6), newest `created_at` first, no paging |
| GET | `/orders/{id}` | the order view (section 6) plus the paid cart's `verdict` (section 3) and the mandate's `log` (section 4) |
| POST | `/orders/{id}/ship` | demo simulator: mark shipped |
| POST | `/orders/{id}/deliver` | demo simulator: `{matches: bool}` → release or dispute |
| POST | `/passkeys/register/begin` | → WebAuthn creation options: `rp` (`id`, `name`), `user` (`id`, `name`, `displayName`), `challenge` (32 random bytes, base64url), `pubKeyCredParams` (ES256, RS256), `excludeCredentials`, `authenticatorSelection.userVerification: "required"`, `attestation: "none"`, `timeout`. Core stores the challenge for the user: single use, valid 5 minutes. Refused with `already_enrolled` if the user already has a passkey (section 8, "Users") |
| POST | `/passkeys/register/finish` | the browser's registration response (`id`, `rawId`, `response.clientDataJSON`, `response.attestationObject`, `response.transports`, `type`) → 201 `{credential_id, created_at}`. Verified with `py_webauthn`: type `webauthn.create`, the stored challenge (unused and unexpired), the origin and RP ID hash as in section 8, and the user-present and user-verified flags. Reasons: `challenge_expired`, `verification_failed`, `uv_required`, `credential_exists` |
| GET | `/passkeys` | the user's passkeys: `[{credential_id, transports, created_at}]`, for `allowCredentials` in `/approve-cart` |
| GET | `/health` | runs `SELECT 1` against Core's database. Reachable: 200 `{"status": "ok", "database": "reachable"}`. Unreachable: 503 `{"status": "error", "database": "unreachable"}`, within about 3 s (connect timeout and pool wait are both 3 s). No auth, no business data |

The OpenAPI spec FastAPI generates is the source of truth once code exists; this table is the plan it must match. The frontend generates its TypeScript types from it.

### Core ↔ LLM service

Calls go one way: Core → LLM service. The LLM service holds no data and no credentials, and never calls Core (D5, D6). Core runs the agent loop (D6, D7).

| Method | Path | In | Out |
|---|---|---|---|
| POST | `/parse` | `{raw_request}` | `{slots, max_total}` |
| POST | `/agent/step` | `{slots, max_total, seller_allowlist, history: [{proposal, results}]}` | one proposal (below) |
| POST | `/judge` | `{soft: [...], product: {product_id, prod_name, detail_desc, ...text fields}}` | `[{constraint_id, result, quote, source_field}]` |

Core calls `/judge` once per cart item, with the `soft` list of that item's slot.

An agent-step proposal is one of exactly two kinds:

```json
{ "kind": "search", "filters": { "q": "joggers", "category": "Trousers", "color": "Dark Blue", "size": "M", "max_price": 6000 }, "rationale": "..." }
{ "kind": "pick", "items": [ { "slot": "slot1", "variant_id": "var_0525500003_M", "qty": 1 } ], "rationale": "..." }
```

- Core runs a `search` itself against `GET /catalog/search`, logs the proposal with `actor: agent`, and sends the results back in `history` on the next step. A search takes one `color`; the agent searches one colour at a time (or none), and the rule engine checks the slot's colour list.
- A `pick` covers the whole cart: one item per slot. Core checks it before pricing or hashing anything. A pick that fails is not executed: Core logs it as rejected and sends back every failing reason, not only the first, in this fixed order:
  1. `unknown_variant`: an item's `variant_id` is not in the catalog. One entry per item.
  2. `unknown_slot`: an item names a slot the mandate does not have. One entry per item.
  3. `duplicate_slot`: two or more items name the same slot. One entry per slot.
  4. `unfilled_slot`: a slot no item fills (the cart is all-or-nothing). One entry per slot.
  5. `qty_mismatch`: an item's `qty` differs from its slot's `qty`. One entry per item; not checked for an item with an unknown slot.
  6. `mixed_sellers`: the items' variants come from more than one seller. One entry, naming the sellers as a set.

  Entries are `{"code": ..., "item": <position in the pick, from 0>}`, `{"code": ..., "slot": "slot2"}` or `{"code": "mixed_sellers", "sellers": [...]}`. Within one code, item entries follow the item's position in the pick and slot entries follow the slot's position in the mandate.
- Any other `kind` is not executed; Core logs it as rejected and asks again.
- At most 12 steps. Rejected picks and rejected kinds count as steps. If no accepted `pick` arrives, the run fails, and Core logs the last rejection reasons so the user sees why.

## 6. Order and ledger

```json
{ "order_id": "ord_51", "intent_id": "int_7f3a", "cart_hash": "sha256:9c1e...", "amount": 4999,
  "escrow": "HELD", "shipped_at": null, "delivered_at": null, "created_at": "2026-10-10T08:02:12Z" }
```

- `escrow`: `HELD` → `RELEASED` (to the seller) | `REFUNDED` (to the buyer's wallet).
- `created_at` is the checkout time.
- **Order view** (`GET /orders`, `GET /orders/{id}`): the order above plus `status` and `mode` (from its mandate, `status` as stored), `seller_id`, `seller_name`, and `items: [{slot, product_id, variant_id, prod_name, color, size, qty, unit_price, image_url}]`, one per cart item in cart order, as they were at checkout. `image_url` is `null` until catalog images are imported. The view never changes when the catalog does (D38).

```json
{ "order_id": "ord_51", "intent_id": "int_7f3a", "cart_hash": "sha256:9c1e...", "amount": 4999,
  "escrow": "HELD", "shipped_at": null, "delivered_at": null, "created_at": "2026-10-10T08:02:12Z",
  "status": "FULFILLING", "mode": "autonomous", "seller_id": "sel_03", "seller_name": "...",
  "items": [ { "slot": "slot1", "product_id": "prd_0525500", "variant_id": "var_0525500003_M",
               "prod_name": "...", "color": "Dark Blue", "size": "M", "qty": 1, "unit_price": 4999,
               "image_url": null } ] }
```

- The ledger is append-only. Each entry is `{entry_id, account, amount, ref, at}`, and balances are sums. Accounts: `wallet:<usr>`, `escrow`, `seller:<sel>`, `stripe_in`, `seed`. A Stripe top-up is `stripe_in → wallet`; a demo top-up (`/wallet/demo-funds`) is `seed → wallet`; checkout is `wallet → escrow`; release is `escrow → seller`; refund is `escrow → wallet`. Stripe top-ups and demo top-ups share one idempotency-key space: replaying a key with a different kind, wallet or amount is refused (`idempotency_key_reused`). Every transfer's two entries sum to 0, so all entries sum to 0, with `stripe_in` and `seed` carrying the negative side.

## 7. Traps and eval cases

Planted near-misses are both seed data and the eval's correct answers, so their format is shared too.

```json
{ "trap_id": "trp_012", "product_id": "prd_9000012", "copied_from": "prd_0525500",
  "changed_field": "detail_desc", "original_sha256": "<hex>",
  "edit": { "start": 0, "end": 11, "text": "Slim-fit" },
  "violates": ["relaxed fit"], "generator_model": "<model id>" }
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
- [open] Events format for `GET /intents/{id}/events`: event names, IDs, run ID, payloads, done and failed events, reconnect with `Last-Event-ID`.
- [open] Tested 2026-10-14: the LLM container connects to `host.docker.internal:5434` (the `db` name does not resolve from it). The database login is the compose default, so the route is usable. Core's port 8000 is likely reachable the same way (untested). Fix before the demo, in `compose.yaml`: a generated database password kept out of the repo, and no published database or Core ports on the demo laptop (D34).
