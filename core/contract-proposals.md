# Proposed contract changes (from Core build)

Proposals moved into PR #2 (docs/design, up to bf5e4e7) are reviewed there, and their full text is in this file's git history. This file holds only gaps not yet moved into the contract. Next number: C17.

**Status: DRAFT, not yet reviewed by the Core owner.** Nothing here is a team position until the owner has reviewed it and posted it on PR #2.

Gaps found in `docs/contracts.md` (and, from C5 on, in the PRD and D18) while building Core. Each item is for the team to accept, change or reject in the PR #2 review. Status tags: [draft] not yet agreed by the Core owner · [proposed] owner agrees, for the team · [accepted] · [rejected] · [open] undecided.

## Open decisions

| Decision | Options | Recommendation | Blocks |
|---|---|---|---|
| [proposed] Money model | Wallet + own ledger (D11/D12) / card hold per order (frontend prototype) | Decided by the Core owner 2026-10-09: wallet + own ledger (D11/D12), for the team on 9 Oct | Core step 2, Frontend-Core freeze |
| [open] C8 (K-pop scenario) | Add / leave out | Add: needed for requests like "dark colours, I'm 170/70" | The K-pop demo scenario |
| [open] Frontend prototype alignment | Catalog: DummyJSON beauty / H&M; manual cart checkout: keep / cut | H&M (D18, D24); cut the manual cart unless the team wants it in scope. Its two agent modes already match the PRD | Frontend build against the contract |
| [open] Dataset ownership | Who downloads and imports; who generates traps | Core owner imports (writes Core's tables); LLM owner generates traps | 10 Oct "dataset imported" milestone |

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

## C15. Catalog search results [draft]

**Gap.** §5 gives `/catalog/search` (and the agent's `search` proposal) its five inputs, `q, category, color, size, max_price`, and nothing else. It does not say: the output shape; how many results come back; whether out-of-stock variants appear; whether `max_price` is inclusive; what a blank value means; what happens to an unknown parameter; or what happens to a `category` or `color` outside the catalog vocabulary.
**Proposal.** What Core builds on `core/catalog-search`:
- Output: `{"products": [{product_id, prod_name, category, detail_desc, seller_id, variants: [{variant_id, color, size, price}]}]}`. `price` is integer cents from the database; stock is not exposed. A product carries only its matching variants.
- At most 20 products (products, not variants), ordered by relevance (`ts_rank`) when `q` is given, then by `product_id`; variants by `variant_id`. No paging or `limit` parameter.
- Tie order: ties break on `product_id`, then `variant_id`, both text. IDs are fixed-format ASCII (`prd_` + 7-digit H&M code; `var_` + 10 digits + size), so `C` and `en_US.UTF-8` give the same order. If the ID format ever changes, sort with `COLLATE "C"` so the 20-product cut stays the same on every database.
- Only variants with stock > 0 are returned. Every given filter must hold on the same variant, so "Black, size M" never matches a product that is Black only in S.
- `max_price` is inclusive (`price <= max_price`) and must be >= 0.
- A blank or whitespace-only value means "no filter".
- An unknown parameter or key is rejected (422), so the agent can't believe it filtered on something Core ignored.
- `category` and `color` are exact, case-sensitive H&M values (`product_type_name`, `colour_group_name`), the same values the rule engine checks. A category outside D24's three is a 422 (FastAPI's default body); a colour no variant has is a 422 with `{"detail": {"field": "color", "allowed": [...]}}`, so the agent can correct it on its next step instead of reading an empty result as "no such product". Sizes stay unchecked while sizes are [open].
- `q` is English full-text over `prod_name` and `detail_desc`, every word required. A stop-word-only `q` matches nothing, and any word not in the text (such as "navy") empties the result, so the agent prompt should put colour, size and price in their own fields and use `q` only for listing words.
**Affects.** contracts.md §5 (`search` proposal and `/catalog/search`), the agent prompt (LLM owner), the frontend search.

## C16. A `seed` account for the demo balance [draft]

**Gap.** D11 makes a seeded wallet balance the demo fallback when Stripe is not used, but §6's account list (`wallet:<user_id>`, `escrow`, `seller:<seller_id>`, `stripe_in`) has no source for that money, and D12's invariant ("all balances sum to total top-ups") counts only Stripe top-ups. Booking seeds from `stripe_in` would make the dispute history show a demo seed as a Stripe top-up.
**Proposal.** What Core builds on `core/payment`:
- A `seed` account in §6's account list, and a `seed` transfer kind next to `credit` (Stripe top-up), `hold`, `release` and `refund`. A seed moves `seed → wallet:<user_id>`; a top-up moves `stripe_in → wallet:<user_id>`.
- Seeds and top-ups share one idempotency-key space; replaying a key with a different kind, wallet or amount is refused (`idempotency_key_reused`).
- D12's invariant restated as "all balances sum to total top-ups plus total seeds". In signed form, which Core tests: every transfer's two entries sum to 0, so all entries together sum to 0, with `stripe_in` and `seed` carrying the negative side.
**Affects.** contracts.md §6, decisions D12.
