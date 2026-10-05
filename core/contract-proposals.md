# Proposed contract changes (from Core build)

Gaps found in `docs/contracts.md` (and, from C5 on, in the PRD and D18) while building Core. Nothing here is applied to the contract; each item is for the team to accept, change or reject in the PR #2 review. Status tags: [proposed] · [accepted] · [rejected].

## C1. Passkey challenge: which bytes? [proposed]

**Gap.** §1 says the challenge is `sha256(canonical({...}))`, and Conventions says hashes are written as `"sha256:<hex>"`. WebAuthn takes the challenge as raw bytes, so the frontend and Core must agree whether those bytes are the 32-byte digest or the UTF-8 text `sha256:9c1e...`. If they disagree, every signature fails verification.
**Proposal.** The challenge is the raw 32-byte digest (base64url inside `clientDataJSON`, as WebAuthn does already). The `"sha256:<hex>"` form is for storage and display only.
**Affects.** Frontend (passes the challenge to `navigator.credentials.get`), Core (verifies).

## C2. Times inside hashed payloads need one exact string format [proposed]

**Gap.** "ISO 8601 in UTC" allows `2026-10-11T08:00:00Z`, `2026-10-11T08:00:00.000Z` and `2026-10-11T08:00:00+00:00`. All mean the same moment but hash differently. `expires_at` is part of the signed mandate: if Core stores it as a Postgres timestamp and re-renders it with Python's `isoformat()` (which writes `+00:00`), the recomputed challenge no longer matches what the user signed.
**Proposal.** Every time in a hashed or signed payload is written exactly `YYYY-MM-DDTHH:MM:SSZ`: second precision, literal `Z`. Core keeps the signed payload's strings as signed, or renders times with one shared formatter.
**Affects.** Core (mandate storage, challenge recomputation), Frontend (any time it sends inside a mandate edit).

## C3. Numbers in hashed payloads: integers only, within ±(2^53 − 1) [proposed]

**Gap.** Conventions forbids floats for money but says nothing about numbers in hashed payloads generally. RFC 8785 allows floats, and formats them in a way that is easy to get subtly wrong across languages; integers above 2^53 silently lose precision in JavaScript.
**Proposal.** Add to Conventions: numbers in any hashed or signed payload are integers within ±(2^53 − 1). Core's helper (`core/src/core/canonical.py`) already rejects anything else, naming the field (`float 49.99 at $.items[0].unit_price`).
**Affects.** Anyone adding a field to the mandate or cart shapes.

## C4. Clarify "keys sorted", and publish reference hashes [proposed]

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
