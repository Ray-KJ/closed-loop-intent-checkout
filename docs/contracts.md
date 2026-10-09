# Contracts

The shapes every part of the system agrees on. Frontend, Core and the LLM service each build against this file; a change here is a team decision, not a local edit. Status: **DRAFT for team review**. Items marked [open] need a decision before the freeze.

## Conventions

- **Money** is an integer in cents, with currency `SGD`. `4999` = $49.99. Never floats.
- **Times** are ISO 8601 in UTC (`2026-10-10T08:00:00Z`). Every time inside a hashed or signed payload is written exactly `YYYY-MM-DDTHH:MM:SSZ`: second precision, literal `Z` (not `.000Z`, not `+00:00`). The same moment written another way hashes differently, so Core keeps a signed payload's strings exactly as signed, or renders times with one shared formatter.
- **IDs** are prefixed strings: `int_` intent, `usr_` user, `prd_` product, `var_` variant, `sel_` seller, `ord_` order. Products keep the H&M article/product code inside the ID (`prd_0108775`, `var_0108775015_M`).
- **Canonical JSON** (used for signing and hashing): RFC 8785 (JCS): keys sorted by UTF-16 code units, no whitespace, UTF-8. Use a JCS library (Python `rfc8785`, JS `canonicalize`), never `sort_keys`, which sorts differently once keys are non-ASCII. RFC 8785 does not normalize unicode, so a precomposed `é` and `e` + combining accent hash differently. Every component that hashes uses the same helper.
- **Hashes:** both the passkey challenge and `checkout_hash` are `sha256` over canonical JSON. The `"sha256:<hex>"` form is for storage and display only. A passkey challenge is the raw 32-byte digest (WebAuthn carries it base64url-encoded inside `clientDataJSON`), never the UTF-8 text `sha256:...`.
- **Numbers in hashed or signed payloads** are integers within ±(2^53 − 1). No floats anywhere in them, not only for money: RFC 8785 float formatting is easy to get subtly wrong across languages, and larger integers lose precision in JavaScript. Core's helper rejects anything else, naming the field.
- **Reference hash:** the section 2 example cart hashes to `sha256:6b88e71b7ee718828711c0ea441b0887732e4538a3e9afc18d511dcbbf87e225`. Every component that hashes should reproduce this value in a test.

## 1. Mandate

What the user wants, signed by their passkey. Created by `/parse`, edited by the user while `DRAFT`, frozen once `APPROVED`.

```json
{
  "intent_id": "int_7f3a",
  "user_id": "usr_01",
  "raw_request": "navy cotton joggers, size M, under $60, relaxed fit",
  "mode": "autonomous",
  "hard": {
    "category": "Trousers",
    "color": "Dark Blue",
    "size": "M",
    "max_price": 6000,
    "qty": 1
  },
  "soft": [
    { "id": "s1", "text": "cotton" },
    { "id": "s2", "text": "relaxed fit" }
  ],
  "seller_allowlist": null,
  "expires_at": "2026-10-11T08:00:00Z",
  "status": "APPROVED",
  "signature": { "credential_id": "...", "authenticator_data": "...", "client_data_json": "...", "signature": "..." },
  "checkout_hash": null,
  "created_at": "2026-10-10T08:00:00Z"
}
```

- `mode`: `autonomous` (the check is a gate: no checkout on a fail) or `confirm` (the check is shown on the review screen; the user approves the cart with the passkey).
- `hard` fields are checked in code and use catalog vocabulary: `category` = H&M `product_type_name`, `color` = H&M `colour_group_name`. Any `hard` field may be `null` (no constraint).
- `soft` constraints are anything without a structured catalog field (material, care, fit, style). These go to the LLM judge.
- **What gets signed:** the passkey challenge is the raw 32-byte digest `sha256(canonical({intent_id, user_id, mode, hard, soft, seller_allowlist, expires_at}))` (see Conventions). `status`, `signature` and `checkout_hash` are excluded, because they change after signing.
- `seller_allowlist`: `null` = any seller.
- `expires_at` is set by Core when `POST /intents` creates the mandate, to `created_at` + 24 hours. It is never taken from `/parse` or the client, is written exactly as `YYYY-MM-DDTHH:MM:SSZ` (second precision, literal `Z`; see Conventions), and cannot be edited in `DRAFT` (`PATCH` edits only `hard` and `soft`). It is a signed field, so it is fixed before signing.

## 2. Cart

What the agent proposes. One seller and one product per cart (the PRD scope is single-product purchases).

```json
{
  "intent_id": "int_7f3a",
  "seller_id": "sel_03",
  "items": [
    { "variant_id": "var_0108775015_M", "product_id": "prd_0108775", "qty": 1, "unit_price": 4999 }
  ],
  "total": 4999,
  "currency": "SGD"
}
```

- **The agent proposes only `variant_id` and `qty`.** Core fills in `seller_id`, `product_id`, `unit_price` and `total` from the database. Prices the agent writes are never trusted.
- `checkout_hash = sha256(canonical(cart))`. It is written to the mandate when the cart passes the check (autonomous), or by `/approve-cart`, after the assertion is verified, together with the approval record (confirm; see section 4). Checkout is rejected if the cart being paid for hashes differently.

## 3. Verdict

The result of checking one cart against one mandate.

```json
{
  "intent_id": "int_7f3a",
  "cart_hash": "sha256:9c1e...",
  "overall": "fail",
  "constraints": [
    { "constraint": "hard.size", "result": "pass", "actor": "rule_engine",
      "evidence": { "field": "variant.size", "value": "M" } },
    { "constraint": "hard.max_price", "result": "pass", "actor": "rule_engine",
      "evidence": { "field": "cart.total", "value": 4999 } },
    { "constraint": "soft.s2", "result": "fail", "actor": "llm_judge",
      "evidence": { "quote": "Slim fit", "source_field": "detail_desc" },
      "model": "<model id>" }
  ],
  "checked_at": "2026-10-10T08:02:11Z"
}
```

- `result` per constraint: `pass` | `fail` | `exception` (cannot tell; the user decides).
- `overall`: any `fail` → `fail`; otherwise any `exception` → `exception`; otherwise `pass`.
- **Quote guard (enforced in Core):** a judge verdict whose `quote` is not an exact substring of the named product field is downgraded to `exception`. The judge cannot pass or fail anything on evidence that is not in the listing.
- **Fail closed:** if the LLM service errors or times out, the affected soft constraints are `exception`, never `pass`.
- `actor` values: `user` | `agent` | `rule_engine` | `llm_judge` | `platform_ops`. The same set is used in the lifecycle log.

## 4. Lifecycle

States: `DRAFT → REGISTERED → APPROVED → FULFILLING → COMPLETED | COMPLETED_WITH_EXCEPTIONS | FAILED | REVOKED | EXPIRED`.

| From | To | Trigger | Actor | Guard |
|---|---|---|---|---|
| — | DRAFT | `POST /intents` | user | `/parse` returned a mandate |
| DRAFT | REGISTERED | user confirms the parsed mandate | user | — |
| REGISTERED | APPROVED | passkey signature verified | user | signature over the canonical mandate |
| APPROVED | FULFILLING | checkout | platform_ops | see "Checkout" below |
| FULFILLING | COMPLETED | delivery matches the mandate | platform_ops | escrow released (escrow → seller) |
| FULFILLING | COMPLETED_WITH_EXCEPTIONS | delivered; the user had accepted `exception` constraints | platform_ops | escrow released (escrow → seller) |
| FULFILLING | FAILED | delivery mismatch; the dispute refunds | platform_ops | escrow refunded |
| DRAFT, REGISTERED, APPROVED | REVOKED | user revokes before payment | user | — |
| FULFILLING | REVOKED | user revokes before the seller ships | user | `order.shipped_at` is null; escrow refunded |
| DRAFT, REGISTERED, APPROVED | EXPIRED | `now >= expires_at` (the exact instant is expired) | platform_ops | — |

- **Terminal states** (COMPLETED, COMPLETED_WITH_EXCEPTIONS, FAILED, REVOKED, EXPIRED) never transition again, and no payment is accepted under them.
- After shipment, revocation is rejected; the order goes to the delivery check or a dispute.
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

| Method | Path | Does |
|---|---|---|
| POST | `/intents` | `{raw_request, mode}` → mandate in `DRAFT` (Core calls `/parse`; Core sets `expires_at` = `created_at` + 24 h) |
| PATCH | `/intents/{id}` | edit `hard` / `soft` while `DRAFT` |
| POST | `/intents/{id}/register` | → `REGISTERED`; returns the passkey challenge |
| POST | `/intents/{id}/sign` | passkey assertion → `APPROVED` |
| POST | `/intents/{id}/run` | starts the agent → check → (autonomous) checkout |
| GET | `/intents/{id}/events` | live progress stream (server-sent events) for the agent screen |
| GET | `/intents/{id}` | mandate + latest cart + verdict + log |
| POST | `/intents/{id}/approve-cart` | confirm mode: verifies the passkey assertion over the cart hash, writes the approval record and `checkout_hash`, then runs checkout. Checks before writing: the mandate is in confirm mode and `APPROVED`; `credential_id` belongs to the mandate's `user_id` (any of the user's passkeys, not necessarily the one that signed the mandate); the challenge is the cart hash as the raw 32-byte digest, not the `"sha256:<hex>"` text. Accepts an idempotency key (D13) |
| POST | `/intents/{id}/revoke` | revoke (rules in section 4). If `expires_at` has passed but the stored status hasn't caught up, returns 200 with the new status `EXPIRED`, not an error: no payment can happen, which is what the user wanted. Core persists and logs the move to `EXPIRED` with actor `platform_ops` (not `REVOKED` by the user, since time ran out first); the frontend shows "this request had already expired" |
| GET | `/catalog/search` | `q, category, color, size, max_price` → products with variants |
| GET | `/catalog/products/{id}` | one product, with variants and text fields |
| GET | `/wallet` | balance + ledger entries |
| POST | `/wallet/topup` | `{amount}` → Stripe `client_secret` |
| POST | `/webhooks/stripe` | Stripe only; signature-checked, duplicate-safe |
| GET | `/orders/{id}` | order + escrow status |
| POST | `/orders/{id}/ship` | demo simulator: mark shipped |
| POST | `/orders/{id}/deliver` | demo simulator: `{matches: bool}` → release or dispute |
| GET | `/health` | runs `SELECT 1` against Core's database. Reachable: 200 `{"status": "ok", "database": "reachable"}`. Unreachable: 503 `{"status": "error", "database": "unreachable"}`, within about 3 s (connect timeout and pool wait are both 3 s). No auth, no business data |

The OpenAPI spec FastAPI generates is the source of truth once code exists; this table is the plan it must match. The frontend generates its TypeScript types from it.

### Core ↔ LLM service

Calls go one way: Core → LLM service. The LLM service holds no data and no credentials, and never calls Core (D5, D6). Core runs the agent loop (D6, D7).

| Method | Path | In | Out |
|---|---|---|---|
| POST | `/parse` | `{raw_request}` | `{hard, soft}` |
| POST | `/agent/step` | `{hard, soft, seller_allowlist, history: [{proposal, results}]}` | one proposal (below) |
| POST | `/judge` | `{soft: [...], product: {product_id, prod_name, detail_desc, ...text fields}}` | `[{constraint_id, result, quote, source_field}]` |

An agent-step proposal is one of exactly two kinds:

```json
{ "kind": "search", "filters": { "q": "joggers", "category": "Trousers", "color": "Dark Blue", "size": "M", "max_price": 6000 }, "rationale": "..." }
{ "kind": "pick", "variant_id": "var_0108775015_M", "qty": 1, "rationale": "..." }
```

- Core runs a `search` itself against `GET /catalog/search`, logs the proposal with `actor: agent`, and sends the results back in `history` on the next step.
- Any other `kind` is not executed; Core logs it as rejected and asks again.
- At most 8 steps; if no `pick` arrives, the run fails.

## 6. Order and ledger

```json
{ "order_id": "ord_51", "intent_id": "int_7f3a", "cart_hash": "sha256:9c1e...", "amount": 4999,
  "escrow": "HELD", "shipped_at": null, "delivered_at": null }
```

- `escrow`: `HELD` → `RELEASED` (to the seller) | `REFUNDED` (to the buyer's wallet).
- The ledger is append-only. Each entry is `{entry_id, account, amount, ref, at}`, and balances are sums. Accounts: `wallet:<usr>`, `escrow`, `seller:<sel>`, `stripe_in`. A top-up is `stripe_in → wallet`; checkout is `wallet → escrow`; release is `escrow → seller`; refund is `escrow → wallet`.

## 7. Traps and eval cases

Planted near-misses are both seed data and the eval's correct answers, so their format is shared too.

```json
{ "trap_id": "trp_012", "product_id": "prd_9000012", "copied_from": "prd_0108775",
  "changed_field": "detail_desc", "original": "Relaxed fit.", "planted": "Slim fit.",
  "violates": ["relaxed fit"], "generator_model": "<model id>" }
```

```json
{ "case_id": "case_031", "raw_request": "navy cotton joggers, size M, under $60, relaxed fit",
  "difficulty": "multi_soft", "correct_product_ids": ["prd_0108775"], "trap_product_ids": ["prd_9000012"] }
```

- Traps are generated by a different model family from the judge, so the judge is not grading text in its own phrasing.
- `difficulty` [open]: proposal `single_hard` | `multi_hard` | `single_soft` | `multi_soft`.

## Open before the freeze

- [open] Auth: a demo user switcher (recommended; the passkey is for signing, not login) vs real login.
- [open] Size: H&M has no sizes. The generated layer adds a size set per product type (`XS–XL`, shoe sizes); agree the set.
- [done] Mandate expiry default: 24 h from creation, set by Core (section 1).
- [open] Do `COMPLETED_WITH_EXCEPTIONS` semantics need a user "accept exception" step on the review screen, or is approving the cart with exceptions shown enough? (Proposal: approval is enough.)
- [open] Which judge model, and which family generates traps.
- [open] Money model: wallet + own ledger (D11, D12) vs a card hold per order (as in the frontend prototype). Core owner deciding.
- [open] C7, several products from one seller per cart (proposal): `hard` becomes a list of item slots (each with `category`, `color`, `size`, per-item `max_price`, `qty`) plus a mandate-level `max_total`; one seller keeps it one order, one escrow hold, one dispute; each verdict names its slot. Several sellers per cart stays out of scope.
- [open] C8, colour families and a size chart for vague requests (proposal): `color` takes a list, or a new `colour_value` maps to H&M `perceived_colour_value_name` ("dark colours" → `Dark`); the generated layer adds a height/weight size chart, and `/parse` turns "170 cm / 70 kg" into a size the user signs. A style ("K-pop look") is never checked; the agent turns it into concrete fit words the user approves.
