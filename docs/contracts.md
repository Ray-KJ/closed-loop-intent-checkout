# Contracts

The shapes every part of the system agrees on. Frontend, Core and the LLM service each build against this file; a change here is a team decision, not a local edit. Status: **DRAFT for team review**. Items marked [open] need a decision before the freeze.

## Conventions

- **Money** is an integer in cents, with currency `SGD`. `4999` = $49.99. Never floats.
- **Times** are ISO 8601 in UTC (`2026-10-10T08:00:00Z`).
- **IDs** are prefixed strings: `int_` intent, `usr_` user, `prd_` product, `var_` variant, `sel_` seller, `ord_` order. Products keep the H&M article/product code inside the ID (`prd_0108775`, `var_0108775015_M`).
- **Canonical JSON** (used for signing and hashing): keys sorted, no whitespace, UTF-8 (RFC 8785, JCS). Both the passkey challenge and `checkout_hash` are `sha256` over canonical JSON, written as `"sha256:<hex>"`. Every component that hashes uses the same helper.

## 1. Mandate

What the user wants, signed by their passkey. Created by `/parse`, edited by the user while `DRAFT`, frozen once `APPROVED`.

```json
{
  "intent_id": "int_7f3a",
  "user_id": "usr_01",
  "raw_request": "navy cotton joggers, size M, under $60, machine washable",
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
    { "id": "s2", "text": "machine washable" }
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
- **What gets signed:** the passkey challenge is `sha256(canonical({intent_id, user_id, mode, hard, soft, seller_allowlist, expires_at}))`. `status`, `signature` and `checkout_hash` are excluded, because they change after signing.
- `seller_allowlist`: `null` = any seller.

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
- `checkout_hash = sha256(canonical(cart))`. It is written to the mandate when the cart passes the check (autonomous) or the user approves it (confirm). Checkout is rejected if the cart being paid for hashes differently.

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
      "evidence": { "quote": "Dry clean only", "source_field": "detail_desc" },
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
| FULFILLING | COMPLETED | delivery matches the mandate | platform_ops | — |
| FULFILLING | COMPLETED_WITH_EXCEPTIONS | delivered; the user had accepted `exception` constraints | platform_ops | — |
| FULFILLING | FAILED | delivery mismatch; the dispute refunds | platform_ops | escrow refunded |
| DRAFT, REGISTERED, APPROVED | REVOKED | user revokes before payment | user | — |
| FULFILLING | REVOKED | user revokes before the seller ships | user | `order.shipped_at` is null; escrow refunded |
| any non-terminal | EXPIRED | `expires_at` passes | platform_ops | — |

- **Terminal states** (COMPLETED, COMPLETED_WITH_EXCEPTIONS, FAILED, REVOKED, EXPIRED) never transition again, and no payment is accepted under them.
- After shipment, revocation is rejected; the order goes to the delivery check or a dispute.
- **Checkout is one database transaction:** the cart hash equals `checkout_hash`, then the verdict check (autonomous: `overall = pass`; confirm: a valid passkey approval of this exact cart), then the mandate moves APPROVED → FULFILLING, then the wallet is debited into escrow. All of it happens or none of it does.
- Every transition writes a log entry:

```json
{ "intent_id": "int_7f3a", "from": "APPROVED", "to": "FULFILLING", "actor": "platform_ops",
  "reason": "autonomous checkout, verdict pass", "at": "2026-10-10T08:02:12Z" }
```

## 5. Endpoints

### Frontend ↔ Core

| Method | Path | Does |
|---|---|---|
| POST | `/intents` | `{raw_request, mode}` → mandate in `DRAFT` (Core calls `/parse`) |
| PATCH | `/intents/{id}` | edit `hard` / `soft` while `DRAFT` |
| POST | `/intents/{id}/register` | → `REGISTERED`; returns the passkey challenge |
| POST | `/intents/{id}/sign` | passkey assertion → `APPROVED` |
| POST | `/intents/{id}/run` | starts the agent → check → (autonomous) checkout |
| GET | `/intents/{id}/events` | live progress stream (server-sent events) for the agent screen |
| GET | `/intents/{id}` | mandate + latest cart + verdict + log |
| POST | `/intents/{id}/approve-cart` | confirm mode: passkey assertion over the cart hash → checkout |
| POST | `/intents/{id}/revoke` | revoke (rules in section 4) |
| GET | `/catalog/search` | `q, category, color, size, max_price` → products with variants |
| GET | `/catalog/products/{id}` | one product, with variants and text fields |
| GET | `/wallet` | balance + ledger entries |
| POST | `/wallet/topup` | `{amount}` → Stripe `client_secret` |
| POST | `/webhooks/stripe` | Stripe only; signature-checked, duplicate-safe |
| GET | `/orders/{id}` | order + escrow status |
| POST | `/orders/{id}/ship` | demo simulator: mark shipped |
| POST | `/orders/{id}/deliver` | demo simulator: `{matches: bool}` → release or dispute |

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
  "changed_field": "detail_desc", "original": "Machine wash at 40°C.", "planted": "Dry clean only.",
  "violates": ["machine washable"], "generator_model": "<model id>" }
```

```json
{ "case_id": "case_031", "raw_request": "navy cotton joggers, size M, under $60, machine washable",
  "difficulty": "multi_soft", "correct_product_ids": ["prd_0108775"], "trap_product_ids": ["prd_9000012"] }
```

- Traps are generated by a different model family from the judge, so the judge is not grading text in its own phrasing.
- `difficulty` [open]: proposal `single_hard` | `multi_hard` | `single_soft` | `multi_soft`.

## Open before the freeze

- [open] Auth: a demo user switcher (recommended; the passkey is for signing, not login) vs real login.
- [open] Size: H&M has no sizes. The generated layer adds a size set per product type (`XS–XL`, shoe sizes); agree the set.
- [open] Mandate expiry default (proposal: 24 h).
- [open] Do `COMPLETED_WITH_EXCEPTIONS` semantics need a user "accept exception" step on the review screen, or is approving the cart with exceptions shown enough? (Proposal: approval is enough.)
- [open] Which judge model, and which family generates traps.
