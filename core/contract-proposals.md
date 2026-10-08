# Proposed contract changes (from Core build)

**Status: DRAFT, not yet reviewed by the Core owner.** Nothing here is a team position until the owner has reviewed it and posted it on PR #2.

Gaps found in `docs/contracts.md` (and, from C5 on, in the PRD and D18) while building Core. Nothing here is applied to the contract; each item is for the team to accept, change or reject in the PR #2 review. Status tags: [draft] not yet agreed by the Core owner · [proposed] owner agrees, for the team · [accepted] · [rejected] · [open] undecided.

## Open decisions

| Decision | Options | Recommendation | Blocks |
|---|---|---|---|
| [open] Money model | Wallet + own ledger (D11/D12) / card hold per order (frontend prototype) | Ledger: the PRD thesis (prd.md:15) claims the platform holds the money, and escrow is what makes the stablecoin stretch possible. Atomicity is a minor argument with holds (a failed checkout just cancels the hold). Owner deciding. | Core step 2, Frontend-Core freeze |
| [open] C8 (K-pop scenario) | Add / leave out | Add: needed for requests like "dark colours, I'm 170/70" | The K-pop demo scenario |
| [open] Frontend prototype alignment | Catalog: DummyJSON beauty / H&M; manual cart checkout: keep / cut | H&M (D18, C6); cut the manual cart unless the team wants it in scope. Its two agent modes already match the PRD | Frontend build against the contract |
| [open] Dataset ownership | Who downloads and imports; who generates traps | Core owner imports (writes Core's tables); LLM owner generates traps | 10 Oct "dataset imported" milestone |
| [open] C9 (expiry boundary) | `now >= expires_at` is expired / `now > expires_at` | `>=`: fails closed at the exact instant; the gate already does this | Contract wording for D16; any frontend countdown |
| [open] C10 (verdict must be for this cart) | Require matching `intent_id` and `cart_hash` / any pass verdict | Require both: a pass for cart A must not pay for cart B; the gate already does this | Contract wording for §4 checkout |
| [open] C11 (confirm-mode approval record) | Stored approval record / no separate check (`checkout_hash` written by `/approve-cart` is enough) | Team to decide | Confirm-mode checkout (the gate returns `confirm_not_implemented` until then) |
| [open] C12 (FULFILLING and expiry) | Only DRAFT, REGISTERED and APPROVED expire / any non-terminal state expires, as §4 says now | Only the three before payment: an expired FULFILLING mandate strands its escrow. Core's lifecycle already builds this, by the owner's call | Contract §4 EXPIRED row; flipping Core back is one constant and one test |
| [open] C13 (revoking an expired mandate) | `/revoke` returns 200 with status EXPIRED / returns an error | 200 with EXPIRED: what the user wanted (no payment) is true | `/revoke` response, frontend revoke result |
| [open] C14 (`/health` in the contract) | List it in §5 / leave it out as ops-only | List it: the frontend sees its response through the generated OpenAPI types (D3) | Contract §5 wording; nothing in Core's build |

## C1. Passkey challenge: which bytes? [draft]

**Gap.** §1 says the challenge is `sha256(canonical({...}))`, and Conventions says hashes are written as `"sha256:<hex>"`. WebAuthn takes the challenge as raw bytes, so the frontend and Core must agree whether those bytes are the 32-byte digest or the UTF-8 text `sha256:9c1e...`. If they disagree, every signature fails verification.
**Proposal.** The challenge is the raw 32-byte digest (base64url inside `clientDataJSON`, as WebAuthn does already). The `"sha256:<hex>"` form is for storage and display only.
**Affects.** Frontend (passes the challenge to `navigator.credentials.get`), Core (verifies).

## C2. Times inside hashed payloads need one exact string format [draft]

**Gap.** "ISO 8601 in UTC" allows `2026-10-11T08:00:00Z`, `2026-10-11T08:00:00.000Z` and `2026-10-11T08:00:00+00:00`. All mean the same moment but hash differently. `expires_at` is part of the signed mandate: if Core stores it as a Postgres timestamp and re-renders it with Python's `isoformat()` (which writes `+00:00`), the recomputed challenge no longer matches what the user signed.
**Proposal.** Every time in a hashed or signed payload is written exactly `YYYY-MM-DDTHH:MM:SSZ`: second precision, literal `Z`. Core keeps the signed payload's strings as signed, or renders times with one shared formatter.
**Affects.** Core (mandate storage, challenge recomputation), Frontend (any time it sends inside a mandate edit).

## C3. Numbers in hashed payloads: integers only, within ±(2^53 − 1) [draft]

**Gap.** Conventions forbids floats for money but says nothing about numbers in hashed payloads generally. RFC 8785 allows floats, and formats them in a way that is easy to get subtly wrong across languages; integers above 2^53 silently lose precision in JavaScript.
**Proposal.** Add to Conventions: numbers in any hashed or signed payload are integers within ±(2^53 − 1). Core's helper (`core/src/core/canonical.py`) already rejects anything else, naming the field (`float 49.99 at $.items[0].unit_price`).
**Affects.** Anyone adding a field to the mandate or cart shapes.

## C4. Clarify "keys sorted", and publish reference hashes [draft]

**Gap.** "Keys sorted" reads like ordinary sorting. RFC 8785 sorts by UTF-16 code units, which differs from Python's `sort_keys=True` and from code-point order once keys are non-ASCII. RFC 8785 also does not normalize unicode, so a precomposed `é` and `e` + combining accent hash differently.
**Proposal.** Reword to "keys sorted by UTF-16 code units, per RFC 8785; use a JCS library (Python `rfc8785`, JS `canonicalize`), never `sort_keys`." Add two reference vectors so every component can test its hashing against the same values:
- §2 example cart → `sha256:6b88e71b7ee718828711c0ea441b0887732e4538a3e9afc18d511dcbbf87e225`
- §1 example mandate, signed fields only → `sha256:038bf558eb91877dfa3776de7a6ae5efe85124e3f9028096c67b8283d08528a3`

(Computed with `sha256sum` over the hand-written canonical strings; the same values are asserted in `core/tests/test_canonical.py`.)

## C5. Soft-constraint examples: material and fit, not care [proposed]

**Gap.** The contract (§1), PRD scope paragraph and README use "machine washable" as the example soft constraint. A fit check of H&M `articles.csv` found care instructions in 0.0% of garment descriptions (the one regex hit was a false positive about a microplastics laundry bag). The judge must quote catalog text, so this constraint can only ever come back `exception`.
**Proposal.** Switch the examples to what the text supports: material (mentioned in 71% of garments; T-shirt 90%, Trousers 72%) and fit or cut (77% of Trousers), e.g. "navy cotton joggers, size M, under $60, relaxed fit". Do not generate care text: the judge would then grade our own wording, the weakness D18 gives for rejecting synthetic data, and the eval would flatter itself. Care requests stay unsupported and should show as `exception`, which is honest.
**Affects.** contracts.md §1 example (`soft` s2), PRD scope paragraph, README examples, trap generation (LLM owner).

## C6. Catalog scope from the fit check (refines D18) [proposed]

**Proposal.** Three categories, adults only, label noise filtered:
- `product_type_name` in Trousers, T-shirt, Dress; `index_group_name` in Ladieswear, Menswear, Divided. Baby/Children is out (1,648 of 4,701 Trousers products) because it needs a different size set.
- Drop rows whose description opens as another garment (3.0% of adult Trousers: jumpsuits, leggings, dungarees, shorts; 0.5% of Dress). The dropped list goes to the LLM owner as candidate traps, so traps stay deliberate and labelled (D18).
- Sample down to D18's 300-1,000 products; supply is ample (adult Trousers alone: 2,890).

**Finding that shapes traps.** Every colour variant of a product shares one description (100% of multi-colour products). Colour near-misses are therefore caught only by the hard `color` check, never by the judge; soft near-misses (cotton vs cotton blend) must come from different products with similar wording.
**Affects.** Import script, trap generation, D18 (append a refining entry once agreed).

## C7. Several products from one seller per cart [proposed]

**Gap.** §2 allows one product per cart, and the mandate's `hard` block is one set of constraints (one category, one size, one `max_price`). An outfit ("trousers and a tee, about $100") can't be expressed: it needs constraints per item and a budget for the whole cart, and `max_price` doesn't say whether it is per item or total.
**Proposal.**
- `hard` becomes a list of item slots, each with its own `category`, `color`, `size`, `max_price` (per item) and `qty`, plus one mandate-level `max_total`. A single-product mandate is a list of one slot.
- All items in a cart come from one seller, so a cart is still one order: one checkout, one escrow hold, one delivery, one dispute. Delivery and disputes are all-or-nothing for the order; no partial release or refund.
- Each verdict names the slot it checks, so the review screen can show which item failed.
- Several sellers per cart stays out of scope: it splits one intent into several orders, which the single lifecycle (§4) cannot represent, and needs partial escrow release.

**Note.** "These items go together as one look" stays unverifiable by code or quote; only each item's own constraints are checked. The frontend prototype already shows "max per item" and "max total", so the UI is half-way there.
**Affects.** contracts.md §1 (mandate `hard`), §2 (cart), §3 (verdicts), the generated layer (each seller must stock all three categories, or no seller can fill an outfit), `/parse` and the agent step (LLM owner).

## C8. Colour families and a size chart, for vague requests [draft]

**Gap.** A request like "I'm 170 cm / 70 kg, want a K-pop look, about $100, I prefer dark colours" can't be written as a mandate. `hard.color` takes one exact value, and H&M has no sizes, so nothing turns height and weight into a size.
**Proposal.**
- Let `color` take a list of allowed values, or add `colour_value`, which maps to H&M's `perceived_colour_value_name` (`Dark` covers 54% of Menswear rows). "Dark colours" then becomes `colour_value: "Dark"`.
- The generated layer adds a size chart per product type (height and weight ranges to XS-XL). `/parse` turns "170/70" into a size and shows it in the mandate ("size M, from 170 cm / 70 kg"), so the user signs the size, not the measurements.
- The style itself ("K-pop look") is never checked. The agent turns it into concrete fit and cut words that real descriptions use (relaxed fit, dropped shoulder, wide leg), and the user approves that version. Note: only 12.4% of Menswear descriptions use such words, so matches will be few.
**Affects.** contracts.md §1 (`hard`), the generated layer, `/parse` (LLM owner), the open size item in "Open before the freeze".

## C9. Expiry boundary: the exact instant is expired [draft]

**Gap.** §4 moves a mandate to EXPIRED when "`expires_at` passes", without saying whether the exact instant `now == expires_at` counts as expired. Core's gate and transition function (D16) and any frontend countdown must agree, or a checkout at that second is allowed by one and refused by the other.
**Proposal.** `now >= expires_at` is expired: the check fails closed at the exact instant. Core's checkout gate (`core/src/core/checkout_gate.py`) already does this; the proposal asks the contract to say so.
**Affects.** Core (the checkout gate and the transition function, D16), Frontend (any countdown it shows).

## C10. Checkout's verdict must be for this cart [draft]

**Gap.** §4 requires `overall = pass` at autonomous checkout, but not that the verdict is for the cart being paid for. Read literally, a pass verdict for cart A would authorize paying for cart B.
**Proposal.** Checkout requires the verdict's `intent_id` to equal the mandate's, and its `cart_hash` to equal the hash Core recomputes from the cart being paid for. Otherwise checkout is rejected. Core's checkout gate already does this; the proposal asks the contract to say so.
**Affects.** Core.

## C11. Shape of a confirm-mode approval [draft]

**Gap.** §4 says confirm-mode checkout needs "a valid passkey approval of this exact cart", and §5's `/approve-cart` takes a passkey assertion over the cart hash. Neither section defines the record that checkout reads afterwards, so checkout has nothing to check.
**Proposal, for the team to decide.**
- A stored approval record `{intent_id, cart_hash, credential_id, approved_at}`, written only after the assertion has been verified.
- Also open: whether checkout needs a separate approval check at all, given that `/approve-cart` is what writes `checkout_hash` in confirm mode. If only a verified approval can write `checkout_hash`, the hash comparison may already be the approval check.
- The passkey challenge bytes are covered by C1.

Nothing here is implemented. Core's checkout gate rejects every confirm-mode mandate that reaches the mode check with `confirm_not_implemented` until this is decided.
**Affects.** Core (the gate's confirm branch, `/approve-cart`), Frontend (the approval call).

## C12. FULFILLING does not expire [draft]

**Gap.** §4 lets "any non-terminal" state move to EXPIRED, which includes FULFILLING. A FULFILLING mandate has money in escrow. If it expires, it becomes terminal, so FULFILLING → COMPLETED, FAILED and REVOKED are all rejected afterwards, and no lifecycle move can ever release or refund that escrow. With the proposed 24-hour expiry, any delivery that takes longer than a day would strand the money. D16's own reason ("no window where an expired mandate can still be paid") is about payment, and a FULFILLING mandate has already paid.
**Proposal.** Expiry applies to DRAFT, REGISTERED and APPROVED only. After checkout, delivery and disputes decide the outcome.

Core's lifecycle (`core/src/core/lifecycle.py`) already builds this, ahead of the contract, by the Core owner's call: FULFILLING → EXPIRED is rejected as `not_allowed`, and a FULFILLING mandate's `expires_at` is not checked. If the team rejects this proposal, Core changes back by adding FULFILLING to `EXPIRING_STATES` and replacing `test_fulfilling_does_not_expire`.
**Affects.** Core (lifecycle), contracts §4 EXPIRED row.

## C13. Revoking an expired mandate [draft]

**Gap.** §4 and §5 don't say what `/revoke` reports when the mandate has expired but its stored status hasn't caught up (D16: no timer, so the database still says e.g. APPROVED).
**Proposal.** The lifecycle reports a rejection with reason `expired`, and the mandate moves to EXPIRED, logged with actor `platform_ops`, not REVOKED by the user. The endpoint returns the mandate's new status, EXPIRED, without treating it as an error, because what the user wanted (no payment can happen) is true. The frontend shows "this request had already expired".
**Affects.** Core (`/revoke`), Frontend (revoke result).

## C14. Health route [draft]

**Gap.** §5 lists no health route. Core's skeleton adds `GET /health`, and because the frontend's types are generated from Core's OpenAPI spec (D3), its response shape reaches the frontend whether or not the contract names it.
**Proposal.** Add to §5, Frontend ↔ Core: `GET /health` runs `SELECT 1` against Core's database. Reachable: 200 `{"status": "ok", "database": "reachable"}`. Unreachable: 503 `{"status": "error", "database": "unreachable"}`, within about 3 s (connect timeout and pool wait are both 3 s). No auth, no business data.

Core's skeleton (`core/src/core/routes/health.py`) already builds this shape. If the team names it differently, Core changes the one model there and its two tests.
**Affects.** Contracts §5, Core (`/health`), Frontend (generated types; a "backend down" banner if wanted).
