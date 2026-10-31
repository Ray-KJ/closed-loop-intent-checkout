# Proposed contract changes (from Core build)

Proposals moved into PR #2 (docs/design, up to aca4d6e) are reviewed there, and their full text is in this file's git history. This file holds only gaps not yet moved into the contract. Next number: C43 (C20 is in the contract PR that goes with `core/passkeys`).

**Status: DRAFT, not yet reviewed by the Core owner.** Nothing here is a team position until the owner has reviewed it and posted it on PR #2.

Gaps found in `docs/contracts.md` (and, from C5 on, in the PRD and D18) while building Core. Each item is for the team to accept, change or reject in the PR #2 review. Status tags: [draft] not yet agreed by the Core owner · [proposed] owner agrees, for the team · [accepted] · [rejected] · [open] undecided.

## Open decisions

| Decision | Options | Recommendation | Blocks |
|---|---|---|---|
| [rejected] C8 size half (K-pop scenario) | Add / leave out | Rejected 2026-10-18: the height/weight size chart was cut (D32) | — |
| [open] Frontend prototype alignment | Catalog: DummyJSON beauty / H&M; manual cart checkout: keep / cut | H&M (D18, D24); cut the manual cart unless the team wants it in scope. Its two agent modes already match the PRD | Frontend build against the contract |
| [open] Dataset ownership | Who downloads and imports; who generates traps | Core owner imports (writes Core's tables); LLM owner generates traps | 10 Oct "dataset imported" milestone |

## C8. A size chart, for vague requests (size half) [rejected]

Rejected 2026-10-18: the height/weight size chart was cut from the demo (D32); the user picks a size from `XS`–`XL` directly.

**Gap.** A request like "I'm 170 cm / 70 kg, want a K-pop look, about $100" can't be written as a mandate: H&M has no sizes, so nothing turns height and weight into a size.
**Proposal.**
- The generated layer adds a size chart per product type (height and weight ranges to XS-XL). `/parse` turns "170/70" into a size and shows it in the mandate ("size M, from 170 cm / 70 kg"), so the user signs the size, not the measurements.
**Affects.** contracts.md §1 (`hard.size`), the generated layer, `/parse` (LLM owner), the open size item in "Open before the freeze".

## C15. Catalog search results [accepted]

Moved into contracts §5 and D39 (2026-10-17).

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

## C16. A `seed` account for the demo balance [accepted]

Moved into contracts §6 and D38 (2026-10-16).

**Gap.** D11 makes a seeded wallet balance the demo fallback when Stripe is not used, but §6's account list (`wallet:<user_id>`, `escrow`, `seller:<seller_id>`, `stripe_in`) has no source for that money, and D12's invariant ("all balances sum to total top-ups") counts only Stripe top-ups. Booking seeds from `stripe_in` would make the dispute history show a demo seed as a Stripe top-up.
**Proposal.** What Core builds on `core/payment`:
- A `seed` account in §6's account list, and a `seed` transfer kind next to `credit` (Stripe top-up), `hold`, `release` and `refund`. A seed moves `seed → wallet:<user_id>`; a top-up moves `stripe_in → wallet:<user_id>`.
- Seeds and top-ups share one idempotency-key space; replaying a key with a different kind, wallet or amount is refused (`idempotency_key_reused`).
- D12's invariant restated as "all balances sum to total top-ups plus total seeds". In signed form, which Core tests: every transfer's two entries sum to 0, so all entries together sum to 0, with `stripe_in` and `seed` carrying the negative side.
**Affects.** contracts.md §6, decisions D12.

## C17. A zero or negative ceiling [accepted]

Moved into contracts §1 and D39 (2026-10-17).

**Gap.** §1 counts any non-null `max_total` or `max_price` as a spending ceiling, so a mandate with `max_total: 0` or `-1` passes the `unbounded` check, registers and can be signed, yet no cart can fill it. It fails closed (every price is positive, so no money can move under it), but the user signs a mandate that can never be used, and nothing tells them why.
**Proposal.**
- Reject `max_total < 1` and `hard.max_price < 1` on write as a 422, like an empty `color` list (D31's reasoning: a bad value is refused where it is written).
- Do not report it as `unbounded` at register: that would mislabel a mandate that does have a ceiling, and give the frontend a reason the contract doesn't list.
- Core changes no code for this until the team adopts it; today such a mandate registers.
**Affects.** contracts.md §1 (`max_total`, `hard.max_price`), `PATCH /intents/{id}`, `POST /intents`.

## C18. An expires_at outside the years 1000 to 9999 [accepted]

Moved into contracts §1 and D39 (2026-10-17).

**Gap.** Contracts §1 "Input" names a missing offset and `null` as a 422, but not a time that has no four-digit-year UTC form. `9999-12-31T23:30:00-01:00` is past 9999 once moved to UTC, `0001-01-01T00:30:00+01:00` is before year 1, and `0999-12-31T23:59:59Z` can't be written as the signed form's `YYYY`. Each raised a bare error from `edit_draft`, so a route would have answered 500.
**Proposal.**
- Such a time is a 422 as invalid input, before any other check, with the detail "expires_at must lie in the years 1000 to 9999 in UTC". It is not `expires_too_late` or `expires_too_soon`: the value is malformed, and no `now` puts it in range.
**Affects.** contracts.md §1 ("Input"), `PATCH /intents/{id}`.

## C19. `/parse` takes the draft being edited and may answer with a reply [accepted]

Moved into contracts §5 ("Core ↔ LLM service") (2026-10-21).

**Gap.** Contracts §5 "Core ↔ LLM service" gives `/parse` as `{raw_request}` → `{slots, max_total}`. But `POST /intents/parse` (§5, D39), the frontend's multi-turn brief, takes `current: {slots, max_total} | null`, the draft being edited, and answers `{slots, max_total, reply}`. Core can only relay those if `/parse` itself takes `current` and can return `reply`; today's row has neither.
**Proposal.**
- `/parse` takes `{raw_request, current?}`. `current` is `{slots, max_total}` in the mandate's shape, sent only when the user is editing a draft; Core leaves the key out otherwise, so a parse of a new request is unchanged.
- `/parse` answers `{slots, max_total, reply?}`. `reply` is a string for the chat, or `null` or left out when the service has none; Core passes `null` on.
- Core sends `current` exactly as `POST /intents/parse` received it, and `POST /intents` never sends it.
**Affects.** contracts.md §5 ("Core ↔ LLM service", the `/parse` row). LLM service: `/parse` (LLM owner). Core: `core/llm.py` on `core/passkeys`, built to this already.

## C21. Finish refuses a user who enrolled meanwhile [accepted]

Moved into contracts §5 (the finish rows of the route table and "Errors") (2026-10-21).

**Gap.** Contracts §5 lists `already_enrolled` for `POST /passkeys/register/begin` only. A user can call begin twice before either finish inserts (the first finish has used up its challenge but not yet stored the credential), so begin's check alone lets both finishes store a passkey, against "one passkey per user" (§8 "Users"). Core now refuses the second at finish, with a reason the contract doesn't list for that route.
**Proposal.**
- `POST /passkeys/register/finish` also refuses with 409 `already_enrolled` when the user has a passkey by the time finish stores the credential. Core enforces it with a unique index on `passkey_credentials.user_id`, so it holds however two finishes overlap.
- Both places in §5 that list finish's reasons gain it: the route table's finish row ("Reasons: `challenge_expired`, `verification_failed`, `uv_required`, `credential_exists`") and the "Errors" table's finish row ("409: `credential_exists`" becomes "409: `already_enrolled`, `credential_exists`").
- An addition only, so the freeze (D39) allows it.
**Affects.** contracts.md §5 (the `/passkeys/register/finish` row of the route table and of "Errors"). Core: `core/passkeys.py` and migration 0005 on `core/passkeys`, built to this already. Frontend: treat `already_enrolled` from finish as from begin.

## C22. A blocked run keeps watching [accepted]

Moved into contracts §4, §5 and D40 (2026-10-18).

**Gap.** Contracts section 4 makes a mandate watch for a price drop only when its latest run ended `no_match`. A watch whose first match is a trap ends `blocked`, stops watching, and the real item's later drop starts nothing (demo scenario 4, D40). `watching` is frontend-facing, so from the freeze on Oct 21 its meaning cannot change.
**Proposal.**
- `watching` is `true` when `status` is `APPROVED`, `expired` is `false`, and the latest run ended `no_match` or `blocked`. A confirm-mode run, which ends `awaiting_approval`, is unchanged.
- The price trigger and the events stream's closing rule follow, since both are written in terms of watching.
- Into the contract before 2026-10-21; Core's code can follow with the price-trigger build.
**Affects.** contracts.md section 4 ("Watching"), section 5 (the mandate view's `watching` note), D39. Frontend: no change; a blocked mandate with `watching: true` shows as waiting.

## C23. A watch does not pick a product it already blocked [accepted]

Moved into contracts §5 ("Core ↔ LLM service", the leave-out bullet, and the Run step note) and §4 ("Watching") (2026-10-25). Follow-up for the next Core task: tests for a hard.category fail leaving a product out, a colour, size, max_total or seller_allowlist fail not leaving one out, a left-out product not taking one of the 20 places, and a pick of a left-out product being priced and checked.

**Gap.** After C22, the next price drop re-runs a blocked mandate, and the agent can pick the same product again. The run is blocked again and the real item is never bought.
**Proposal.**
- For each mandate, Core leaves out of the search results it sends to `/agent/step` every product one of whose own rows about the product (`<slot>.hard.category`, `<slot>.soft.*`) was `fail` in an earlier run of that mandate. Rows about the variant or the price (`hard.color`, `hard.size`, `hard.max_price`) and the cart-wide rows (`max_total`, `seller_allowlist`) never leave a product out. The run step's `results` show what the agent was sent.
- Why only those rows: a price fail would hide a product for good, when the price is what the watch waits on; colour and size are per variant, so hiding the product would hide its right variant too.
- A pick of a left-out product is not rejected: it is priced and checked like any other pick.
- Core enforces it rather than asking the agent, so it holds whatever the model does. A product that only had `exception` rows is not left out.
**Affects.** contracts.md section 5 ("Core ↔ LLM service", not frozen), Core's orchestrator.

## C24. A slot with no category never fits a price drop [accepted]

Moved into contracts section 4 (2026-10-19).

**Gap.** Contracts section 4 ("Watching") starts a run on a drop for a mandate with "a slot whose `category` is the variant's product's category". It gives `null` a meaning only for `max_price` ("no ceiling"), not for `category`, so whether a slot with `category: null` fits every drop is left open.
**Proposal.**
- A slot whose `category` is `null` never fits a price drop: read literally, `null` is not any product's category. The price-trigger build does this (Q3, 2026-10-18).
- The other reading, `null` fitting any category, would re-run such a mandate on every drop in the catalog, which goes beyond the contract's words.
- Decided 2026-10-19, before the freeze on 2026-10-21; only Core's matching was ever in question.
**Affects.** contracts.md section 4 ("Watching"). Frontend: no change in shape; a slot with no category never brings its mandate a `price_drop` run.

## C25. approve-cart on a cart that has no verdict [accepted]

**Gap.** Contracts section 5 lists `no_cart` for `/approve-cart` and says `cart_approval_options` needs a verdict that is not `fail`, but not what a cart that is stored and not yet checked (verdict still null) gets. Section 5 has no reason for "not checked yet".
**Proposal.**
- `/approve-cart` on a latest cart with no verdict is 409 `no_cart`, the same as having no cart; `cart_approval_options` is `null` for it. This is checked before the passkey, so the user is never asked to sign a cart the check has not finished with.
- Chosen over a new `not_checked` reason (one more reason for the frontend to learn before the freeze) and `run_in_progress` (wrong when no run is active).
- Settled as written by the Core owner on 2026-10-20, before the freeze on Wed 2026-10-21.
**Affects.** contracts.md section 5 (`/approve-cart` errors, `cart_approval_options`). Frontend: no new reason.

## C26. An idempotency replay returns only a success [accepted]

**Gap.** Contracts section 5 says a repeat with the same key and the same request "returns the first response (status and body)", which read literally includes a stored 409 or 422.
**Proposal.**
- Core stores a response under an `Idempotency-Key` only when the call succeeded (200), and replays only that. A refusal is recomputed from the current state on a retry and changes nothing, so it gives the same answer unless the state moved.
- The case that decides it: a 409 `insufficient_funds` stored under the key would stay stuck after the user tops up and retries with the same key.
- Settled as written by the Core owner on 2026-10-20, before the freeze on Wed 2026-10-21.
**Affects.** contracts.md section 5 ("Idempotency"). Frontend: a retry with the same key after a refusal runs again instead of replaying the refusal.

## C27. Checkout and a demo price change lock rows in opposite order [accepted]

**Gap.** Checkout locks a mandate row and then its variants; the demo price change (`POST /demo/variants/{id}/price`) locks a variant and then, for each watching mandate it starts a run for, the mandate row (the run's foreign key). In opposite orders two transactions can deadlock, and Postgres aborts one with a bare 500.
**Reachability.** Reachable through routes. A confirm mandate whose run 1 ended `awaiting_approval` starts run 2; when run 2 ends `no_match` the mandate is watching, and `/approve-cart` still pays run 1's cart (it reads the latest cart, not the runs). A price drop on a variant of that cart, racing that `/approve-cart`, closes the cycle. The autonomous path cannot: its checkout runs inside a committed `running` run, so the drop's run insert fails on `runs_one_running` before the foreign-key check takes its lock on the mandate.
**Resolution.**
- The price drop now locks its candidate mandates (`FOR KEY SHARE`, in `created_at, intent_id` order) before the variant, the same order as checkout (core/lock-order). No contract change; no new frontend reason.
- The path itself (`/approve-cart` paying run 1's cart after run 2 ended `no_match`, while the mandate shows as watching) is a separate product question, not a locking one, and stays open.
- Slot fit is checked on the unlocked read only, not again on the locked rows. Accepted (Core owner, 2026-10-24): a DRAFT candidate would have to be edited, registered, signed and run to `no_match` between two adjacent statements of the drop, and a drop waiting on an edit's lock sees a DRAFT row and skips it.
**Affects.** `price_trigger.py` only. Frontend: nothing.

## C28. What the walking skeleton had to choose [accepted]

(i) answered by C39 [draft].

(f), (g) and (h) accepted and moved into contracts §5 ("Core ↔ LLM service") (2026-10-23), with (g) widened to malformed picks (`invalid_pick`).

(a) to (e) accepted as built and moved into contracts §3, and (j) into contracts §5 ("Events stream") (2026-10-29). (i) answered for now by C32 (f), in contracts §4 ("Runs and watching").

(g) and (h) built in Core (core/c28-rejections): a bad search or a malformed pick is a rejected step, and every history entry carries its step's `rejections`. What the build had to choose is C33.

**Gap.** Building `POST /intents/{id}/run` (the agent loop, the cart check and the run events) met points the contract leaves open. Core now does what each bullet says; each is for the team to accept, change or reject.
**Proposal.**
- (a) Evidence field names. Section 3 shows `variant.size` and `item.unit_price` but no names for category and colour. Core writes `product.category` and `variant.color`.
- (b) A null hard field. Section 3 says only that `max_total` has no row when null. Core gives a null `category`, `color`, `size` or `max_price` no row either.
- (c) Row order. Section 3 gives none. Core writes, for each slot in mandate order, its hard rows (category, colour, size, max_price), then its soft rows in the slot's order; then `max_total`, then `seller_allowlist`.
- (d) A quote-guard downgrade. Section 3 says the row becomes `exception`, not what its evidence and model are. Core writes evidence `{"quote": null, "source_field": null}` (no quote is backed by the listing) and keeps the judge's `model`, since a model did answer.
- (e) A constraint the judge left out of its answer. Section 3 does not cover it. Core makes it `exception` with null evidence and `model` null, as for an LLM failure. On a duplicate `constraint_id` the first row wins; rows for ids not asked about are ignored.
- (f) [accepted, contracts §5 "Core ↔ LLM service"] `model` in `/judge` rows (for the LLM owner). Section 5's `/judge` row is `{constraint_id, result, quote, source_field}`. Core requires a `model: str` in each row, so the verdict records which model answered (a dispute replay needs it). A row without one fails the shape check, the call counts as an LLM failure, and its soft rows are `exception`. Cost: until the LLM service sends `model`, every live soft row is `exception` ("cannot tell"); an autonomous run still ends `blocked`.
- (g) [accepted, contracts §5 "Core ↔ LLM service"] A search whose filters fail validation (an unknown key, a category outside the vocabulary, a colour no variant has). Section 5 has rejection codes for picks and `unknown_kind` only. Today the run fails `internal_error`; a code such as `invalid_filters`, logged as a rejected step, would let the agent try again.
- (h) [accepted, contracts §5 "Core ↔ LLM service"] Rejection reasons in `history`. Section 5's `history` entries are `{proposal, results}`, so the agent cannot see why a pick or kind was refused. Core sends them as written; adding `rejections` to each entry would let it correct itself.
- (i) A confirm-mode run whose verdict is `fail`. Section 4 gives `awaiting_approval` for confirm mode, but `/approve-cart` refuses a failed cart, so that outcome would wait on something that can never happen. Core does not build confirm-mode outcomes yet; the contract needs one for this case (perhaps `blocked` for both modes).
- (j) When `run.started` is written. Core writes it when the run starts executing, not when the run row is stored. A `price_drop` run waiting for the worker therefore has no events yet, and the stream shows nothing for it until the worker picks it up.
**Affects.** contracts.md section 3 (a to e), section 5 `/judge` (f), section 5 agent steps (g, h), section 4 outcomes (i), section 5 "Events stream" (j). Frontend: nothing changes in shapes it reads.

## C29. The events stream sends `Cache-Control: no-cache` [accepted]

Accepted as built and moved into contracts §5 ("Events stream") (2026-10-29).

**Gap.** Contracts section 5 ("Events stream") fixes the media type, the event lines, keep-alive and closing, but no caching header. Without one, a browser or the Vite dev proxy may cache or hold back a `text/event-stream` response.
**Proposal.**
- `GET /intents/{id}/events` answers with `Cache-Control: no-cache` (the events-stream brief, Q3).
- An addition the frontend sees, which the freeze allows: no page has to change for it. `X-Accel-Buffering` is left out, as there is no nginx in the setup.
**Affects.** contracts.md section 5 ("Events stream"). Frontend: nothing to change; the header only stops caching of the stream.

## C30. Demo funds hands the ledger a per-caller key [accepted]

Accepted as built and moved into contracts §5 ("Idempotency") and §6 (2026-10-29).

**Gap.** Contracts section 5 ("Idempotency") scopes an `Idempotency-Key` to the caller, while section 6 says a ledger key replayed with a different wallet is refused, and the ledger's key column is unique across all users. Passed through unchanged, another user's first use of a key on `/wallet/demo-funds` would be refused (`idempotency_key_reused`), which also reveals that the key exists.
**Proposal.**
- Demo funds hands the ledger a one-to-one key made from (user_id, key), so two users' keys never meet in the ledger, and section 6's different-wallet refusal can't arise for demo funds.
- The caller's own key space is unchanged: a reused key with a different request is still 409 `idempotency_key_reused`, and a key used on `/approve-cart` is shared with demo funds (one key space per caller).
- No shape or reason the frontend sees changes.
**Affects.** contracts.md section 5 ("Idempotency") and section 6 (wording only), `core/wallet.py`. Frontend: nothing.

## C31. The lock order assumes READ COMMITTED [accepted]

`CONNECT_KWARGS` pins READ COMMITTED at connect time (core/lock-order); `test_pool_pins_read_committed` guards it.

**Gap.** Fulfilment's lock order (ship, deliver and revoke), and checkout's (D13), is correct only at READ COMMITTED, where each statement after a lock wait sees what the lock holder committed. Nothing in Core pins the level: `db.py`'s `CONNECT_KWARGS` sets only `connect_timeout` and `autocommit`. At REPEATABLE READ, ship would ship a refunded order with no error: revoke locks the order row but never updates it, so ship's lock succeeds and its older snapshot still shows escrow HELD.
**Proposal.**
- Core pins READ COMMITTED where it makes connections, with a test that reads `SHOW transaction_isolation` on a pool connection.
- Until then, nothing may change the isolation level.
**Affects.** `core/db.py` (a later task), `docs/setup.md` if the server default is documented there. Frontend: nothing.

## C32. What agent wiring had to choose [accepted]

(d) and (f) answered by C39 [draft].

(a) to (d) and (f) accepted as built and moved into contracts §4 ("Runs and watching"), and (e) into contracts §5 ("Core ↔ LLM service") (2026-10-29). (d) and (f) are accepted for now, fix queued before the demo.

**Gap.** Contracts section 4 ("Runs and watching") lists a run's outcomes and reasons but not which checkout refusal maps to which, when a run checks its mandate, or what a confirm run whose check fails ends as. The agent-wiring task had to choose each.
**Proposal.**
- (a) Checkout's `out_of_stock` and `cart_hash_mismatch` (the price changed since the check) both end the run `checkout_failed`/`cart_changed`, as `/approve-cart`'s 409 already does. The contract names `cart_changed` but not the refusals it covers.
- (b) The stop check reads the mandate unlocked before each agent step, after the loop and before ending `blocked` or `awaiting_approval`; on the autonomous-pass path checkout's own lock decides instead. So a revoke that lands after the last check of a confirm or blocked run still records that outcome on a REVOKED mandate (harmless: `/approve-cart` refuses a terminal mandate). And an autonomous run revoked during the judge call still has its passing cart recorded, with `carts.record_check` writing `checkout_hash` onto the REVOKED mandate because it does not read the status; checkout then refuses the terminal mandate under its lock before any money moves, and the run ends `stopped`/`revoked` (test 13). Harmless, but the stored hash belongs to no payable mandate, and the contract does not say whether a run may record an outcome or a hash after its mandate ended. The follow-up is a status guard in `record_check` (write `checkout_hash` only on an APPROVED mandate), a later task: `carts.py` is a non-goal here.
- (c) A run stopped for expiry between steps does not write EXPIRED (a run never moves the mandate except through checkout), while one stopped by checkout does, because checkout commits the move (D16). The stored status therefore depends on where the run noticed; the read side reports `expired` either way.
- (d) A run that finds its mandate in any other non-APPROVED status (for example FULFILLING, moved by `/approve-cart` of an earlier run's cart) fails `internal_error`. The contract has no outcome for it.
- (e) The scripted agent picks only from products whose `seller_id` is in `seller_allowlist`. The real `/agent/step` must do the same, since `/catalog/search` has no seller filter; otherwise the agent can pick another store's cheaper item and the run ends `blocked` on the seller row.
- (f) A confirm run whose check fails ends `awaiting_approval`, with `cart_approval_options` null and no watch, the contract's words for confirm mode (agent-wiring brief, Q1). This answers C28 (i) for now; the contract may still prefer an outcome that does not wait on an approval `/approve-cart` will refuse.
**Affects.** contracts.md section 4 ("Runs and watching": a to d, f), section 5 "Core <-> LLM service" agent steps (e). Frontend: nothing changes in shapes it reads; a confirm run with a failed verdict shows `awaiting_approval` with no approve button.

## C33. What the search and pick checks had to choose [accepted]

(a) to (d) accepted and moved into contracts §5 ("Core ↔ LLM service", the `invalid_filters` bullet) (2026-10-25), (d) as Core does it today. Follow-up for the next Core task: tests for a `max_price` of `6000.0` or `true` and a non-string `q`, `size` or `color`; only `"6000"` and the key order are tested now.

**Gap.** Contracts section 5 ("Core ↔ LLM service") says a search whose filters fail Core's checks gets one `invalid_filters` entry per failing key, and a malformed pick one `invalid_pick` per item. It leaves four points open, which the c28-rejections task had to settle.
**Proposal.**
- (a) [accepted, contracts §5 "Core ↔ LLM service"] Several `invalid_filters` entries come by key, in code-point order (`alpha`, `category`, `max_price`, `zeta`), not in the order received or pydantic's order: JSON object order means nothing, and pydantic's would tie the contract to a library detail (c28-rejections brief, Q4).
- (b) [accepted, contracts §5 "Core ↔ LLM service"] A non-string `q`, `size` or `color` (for example `5`) is `invalid_filters` naming that key, like the listed checks, rather than a crash or an absent value: treating it as absent would run a search the agent never asked for (Q2).
- (c) [accepted, contracts §5 "Core ↔ LLM service"] The agent's `max_price` parses strictly: `"6000"`, `6000.0` and `true` are `invalid_filters` on `max_price`, matching the contract's "not an integer" and the integers-never-floats money rule. GET `/catalog/search` stays lax, since query strings are text (Q3).
- (d) [accepted, contracts §5 "Core ↔ LLM service"] A `size` outside the size set (`"XXL"`, `"m"`) is not checked anywhere: such a search is accepted, matches no variant and returns `results: []`, and the step counts. Kept as is (2026-10-25): a signed `hard.size` is always in the set and the rule engine checks the pick, so a bad search size costs steps, not a wrong cart; `invalid_filters` on `size` would promise a check Core does not make. Revisit if the agent's evals show it mangling sizes.
**Affects.** contracts.md section 5 ("Core ↔ LLM service", agent steps). Frontend: nothing.

## C34. Catalog-aware requirement collection before a formal mandate [draft]

(b) and (c) accepted and moved into contracts §5 (`POST /intents/collect`, the Collection result and its input rules, the collect form of `/parse`) (2026-10-29). (a) accepted for the collect call only: the `/parse` calls behind `POST /intents` and `POST /intents/parse` send no `catalog_options`. (d) and (f) still [draft]; (d)'s path format (`<slot>.hard.<field>`, `max_total`) is in the contract as the confirmation paths Core checks. (e) deferred. No `features.intent_collection` flag: a 404 or 405 from the route means chat is not available. The new route is proposed as an addition under the freeze in D41.

**Submitted.** 2026-10-27, frontend/LLM owner; pending Core owner and team review.
No production contract or Core route has been changed. The existing frontend/LLM
branch and optional local preview are prototypes of the behavior, not approval of
an API change.

**Gap.** The current `/parse` result is a formal-shaped draft with positive `qty`.
It cannot distinguish an unanswered null from explicitly accepting any color/size,
or report that a request is unsupported or needs a purchase-switch decision. A
frontend prefill of quantity 1 / SGD 60 can consequently look like a user answer.
The LLM also needs the actual catalog vocabulary to expand "light colors" without
inventing available shades. At creation, re-parsing a transcript can reintroduce a
rejected book request or lose reviewed/manual conditions.

**Proposal.** Review these parts separately:

- **(a) Core-to-LLM vocabulary.** [accepted, collect call only, contracts §5] Core supplies optional `catalog_options:
  {categories, colors, sizes}` on LLM `/parse`, from the same internal source as
  `GET /catalog/options`. Send it on both conversation calls and any creation-time
  re-parse. LLM never calls Core/DB. This is vocabulary, not stock or proof that
  every combination exists. Legacy calls without options remain supported.
- **(b) Separate collection DTO.** [accepted, contracts §5] LLM `/parse` opts in with `mode: "collect"` and
  receives `{raw_request, current, confirmed_fields, pending_switch, catalog_options}`.
  Its result is `{draft, status, confirmed_fields, missing_fields, reply}`. Only this
  unsigned chat draft permits `qty: null`. `status` is `needs_input`, `ready`,
  `out_of_scope` or `confirm_switch`; these are dialogue states, never new mandate
  lifecycle states. Replies follow the user's language. IDs and independent
  `hard.max_price` / `max_total` survive edits.
- **(c) Public interface decision.** [accepted, contracts §5] Prefer adding a dedicated opt-in
  `POST /intents/collect`, taking `{raw_request, current, confirmed_fields,
  pending_switch}` and returning the collection result above. Keep existing
  `/intents/parse` request/response types unchanged. The chat draft's nullable
  quantity belongs to the new DTO, not the existing formal `current` type.
  The existing prototype instead tests an optional `collection` wrapper on
  `/intents/parse`. That prototype widens the old `current.qty` type and returns
  a different top-level result, so it MUST NOT be described as an automatically
  freeze-compatible optional-field addition. A negotiated version/explicit freeze
  exception would be needed to keep that wrapper. Core owner/team must choose the
  production interface, including whether a new route is allowed under D39.
- **(d) Confirmation semantics.** [draft; path format in contracts §5] Record paths such as `slot1.hard.color`,
  `slot1.hard.qty`, `max_total`. Null plus no confirmation means unanswered;
  confirmed null color/size means explicitly any. Missing quantity stays null,
  not 1. Resolved color-family selections are concrete, reviewable suggestions,
  shown before signing. An unsupported request preserves the supported draft;
  its transcript/refusal never becomes the active request. A pending null category
  is not an established purchase, so a later category answer completes that slot
  without a keep/reset question. A real purchase switch waits for keep/reset.
- **(e) Reviewed creation.** [deferred] Consider an optional `reviewed_draft: {slots, max_total}`
  on existing `POST /intents`, alongside its unchanged `raw_request` and `mode`.
  When present, Core validates it as a FORMAL draft (positive quantity, spending
  ceiling, exact vocabulary, unique IDs), canonicalizes it and uses those exact
  choices, rather than silently replacing them with a second LLM interpretation.
  It is no more trusted than an existing user PATCH. Identity, expiry, seller
  permissions, registration/signing and payment checks remain Core-owned. Legacy
  creation without the field remains unchanged. This field is a proposal only;
  the current frontend still sends a reconstructed request followed by exact PATCH.
- **(f) Readiness.** [draft] New collection clients ask for category/quantity and a spending
  ceiling, plus a specific or explicitly-any color/size. Optional soft conditions
  remain welcome. `ready` enables review, never automatic signing/payment. Core
  still validates the formal mandate; existing clients' nullable category/size
  semantics are not retrospectively changed. Model/provider failure remains an
  error, never a fabricated successful draft or invented budget.

**Freeze/rollout.** Core-to-LLM shapes are not frozen by D39, but still need team
agreement here. Do not widen an existing frontend-facing field or remove required
response fields without review. If approved, add optional feature advertisement
on `/catalog/options`, e.g. `features.intent_collection`, and enable the new UI
only once the chosen production interface works. The isolated local preview is
explicitly labeled and disables purchase/signing; it is not a production endpoint.

**Acceptance examples.**
- With test options White / Off White / Light Blue, "light colors, SGD 50 total"
  stores the concrete colors and 5000 cents, leaves category/size/qty unanswered,
  and asks for them. "One dress, size M" completes that same draft, retaining
  colors and budget. No quantity/budget is invented.
- A book request stays outside the brief; a later dress request has no book title
  in its structured conditions or creation text. Changing categories asks keep/reset.
- Explicit any differs from unanswered through chat, manual edits, save/reload and
  review. Every explicitly requested budget survives creation without conversion.
- Existing `/intents/parse` clients, mandate states, signed shapes and error
  envelopes keep their current meaning. Exact new-route/error mappings require
  Core review before rollout.

**Affects.** contracts §§1, 5 (frontend/Core and Core/LLM), optional catalog feature
metadata, collection validation, reviewed creation, frontend adapters and tests.
No new DB/provider credentials or LLM-to-Core access.

## C35. Alternative sizes for one chosen variant per slot [draft]

Deferred (2026-10-29). For the LLM owner: Core's `POST /intents/collect` refuses `size_allowlist` (a request with it is a validation 422, an answer with it is 503 `llm_unavailable`), so collect mode should stop emitting it until C35 lands.

**Submitted.** 2026-10-27, frontend/LLM owner; pending Core owner and team review.
Multi-size authorization is NOT implemented or enabled by this proposal. The
unsigned collection prototype now records accepted alternatives without forcing
a single choice: its chat-only `hard.size_allowlist` holds two or more sizes with
scalar `size: null`. The frontend maps this to local `preview_sizes`, can save it
and continue chatting, but blocks formal review/signing. `missing_fields` includes
`size_support` while purchasing support is pending. The local adapter relays this
experimental DTO; no production Core route, mandate field, matching or signature
has changed. Legacy `/parse` and formal mandates still reject the new key. This
prototype is not approval of the signed-field proposal below.

**Gap.** `hard.size` is one XS/S/M/L/XL string or null. "S or M is fine" cannot be
represented faithfully; choosing one silently loses a valid alternative, while
null incorrectly authorizes every size. `/catalog/options.sizes` already listing
five values only describes vocabulary, not support for a size-list constraint.

**Proposal.**
- Add optional `hard.size_allowlist: string[] | null`; keep `hard.size`'s existing
  type and meaning. If the new key is absent, use legacy `hard.size` exactly as
  today. When it is present, require `hard.size: null` to avoid contradictory
  constraints. A non-empty list is OR membership; present null means any size.
  Reject an empty list, unknown size, wrong type or conflicting scalar/list with
  422 using the agreed existing error envelopes. Do not silently drop new fields.
- For new feature-enabled mandates, "S or M is fine" becomes this hard fragment:
  `{"size": null, "size_allowlist": ["M", "S"], "qty": 1}`. Core deduplicates/sorts
  the list in code-point order, as a set under Conventions. The shopper sees both
  acceptable sizes before signing; it is not a preference ranking.
- One slot still picks ONE variant. With qty 2, this means two units of S OR two
  units of M. "S and M, one each" is mixed-variant allocation and stays out of
  scope; clarify instead of treating it as OR or creating extra slots. This does
  not add a multi-product UI or change the existing slot/cart limits.
- LLM/collection preserve a size list across turns and changes; unanswered versus
  explicit any still uses confirmation metadata. Frontend shows clickable size
  alternatives plus explicit Any; no height/weight inference. One selected size
  also works. Choosing Any clears the list deliberately, not because nothing is
  selected. Proposed confirmation path: `<slot>.hard.size_allowlist` for new drafts.
- Keep `/catalog/search` and agent search filters single-size string/null. The
  agent may search accepted sizes separately or search broadly and inspect the
  returned variants. Do not send a list to existing `filters.size`, increase the
  12-step cap implicitly, or assume every color/size combination is in stock.
- Core must enforce `variant.size in size_allowlist` in the rule engine, checkout
  and rechecks, and use the same predicate for price-watch matching. New-list
  verdict rows should identify `<slot>.hard.size_allowlist` with the actual scalar
  `variant.size`; legacy `.hard.size` rows remain unchanged. Soft judging is unchanged.
- Include the new field in the canonical signed payload when present; normalize
  it BEFORE hashing/signing. Changing the accepted list after signing is not an
  editable permission. Do not insert the new key (even null) into old stored/signed
  records on read or change old hash vectors. New reference vectors must cover
  duplicate/reordered size lists and tampering with an approved allowlist.

**Rollout/open decisions.** This adds a signed field, not a cosmetic checkbox.
Core/LLM/frontend validators, views, storage serialization, signing, matching and
agent behavior need coordinated review. Advertise an optional capability such as
`features.size_allowlist` only when the whole feature is supported; older Core
must not silently ignore it while receiving scalar `size: null`. The team must
also settle how older frontends are prevented from presenting/signing a new-list
mandate as "Any size". Keep multi-size API/signing disabled until this is accepted
and implemented; an unsigned collection preview does not enable the feature. Replacing
`hard.size` directly with a list is a breaking alternative
and would require a separately approved freeze exception.

**Acceptance examples.** S/M accepts an S or M variant and rejects L; empty/unknown
lists are refused; Any is explicit; two units do not split across sizes; searches
keep their existing schema/step limit; price watches respect the allowlist; both
budget limits remain independent; all legacy mandates/hash vectors are unchanged.

**UI-only changes that need no contract change.** Removing the color search and
"Not answered yet" button, displaying all existing color swatches, and hiding the
per-unit price input do not change wire fields. Preserve unanswered-vs-any state
internally and retain any explicit per-unit cap in serialization/checks and the
signing summary. Hiding a control must not silently loosen an existing limit.

**Affects.** contracts Conventions and §§1, 3, 5; mandate/parse/agent DTOs; Core
validation, price watches and checkout; signing/hash vectors; frontend selection
and review. Exact public validation/error mappings remain for Core owner review.

## C36. Mandate rules that match the LLM service's agent request [draft]

**Gap.** The LLM service's `/agent/step` request (`AgentRequest`) refuses a slot whose `category` is outside `Trousers`, `T-shirt`, `Dress`, a blank or whitespace-only soft `id`, soft `text` or slot `id`, and a blank seller name in `seller_allowlist`. Contracts §1 states none of the blank-string rules for a mandate; it states them only for the chat draft (§5, "Collection"). Core accepted all of these, so a draft edited with `PATCH /intents/{id}`, then signed and run, got a 422 from the service on every step and ended `failed`/`llm_unavailable` while the service was up (agent-adapter review, Round 1).
**Proposal.**
- Core refuses, on `POST /intents` (422 `parse_invalid`) and `PATCH /intents/{id}` (validation 422 naming the field), and before anything is written: a `hard.category` other than `null`, `Trousers`, `T-shirt` or `Dress`; a soft `id` or `text` that is empty or whitespace only; a slot `id` that is empty or whitespace only; a `seller_allowlist` entry that is empty or whitespace only.
- The category rule needs no contract change: §1 already says `category` uses the catalog's vocabulary, which is the three categories (D24).
- Proposed §1 wording for the rest, in the `slots` bullet: "Slot ids, soft ids and soft texts are not blank (not empty, not whitespace only)." And in the `seller_allowlist` description: "Each seller name is not blank."
- Why: a mandate holding one of these values could never run, since every agent step would be refused. Refusing it at create or edit tells the user while the draft can still be fixed.
**Affects.** contracts.md §1 (`slots`, `seller_allowlist`). LLM service: nothing, its request rules are the reference. Frontend: the 422 on `PATCH` can now name these fields.

## C37. Agent runs search only the mandate's allowed sellers [draft]

**Gap.** The run's search has no seller condition. With no `q`, results come by `product_id` and stop at 20 (contracts §5, `GET /catalog/search`), so on the real catalog other sellers' products fill all 20 and an allowed store's product can be cut. The agent only sees what Core's search returns (D6), so it cannot pick that product, and a pick from another store ends the run `blocked` (C32 e). The demo trap `prd_demo_0525500` sorts after every `prd_<digit>` id and never appeared (scene 2, 2026-10-30 run-through).
**Proposal.**
- Contracts §5, "Core ↔ LLM service", the `search` bullet: "except for the leave-out below" becomes "except for the leave-out and the seller filter below".
- A new bullet after the leave-out: "Every search of a run keeps only products whose `seller_id` is in the mandate's `seller_allowlist`, any seller when it is `null`, inside the search, before the ranking and the 20-product cap. The list is read from the mandate, never from the proposal. The step's `results`, in `history` and in its `agent.step` event, are what the agent was sent. `GET /catalog/search` has no seller filter."
- The C32 e bullet ("`/catalog/search` has no seller filter, so ...") becomes: "The agent picks only from products whose `seller_id` is in the allowlist; Core's search already keeps only those, and the rule engine still checks the cart's seller."
- §5 "Run step": "after the leave-out" becomes "after the leave-out and the seller filter".
- Freeze (D39): the frontend-facing field is the `agent.step` event's `results`. Its type and its meaning ("what the agent was sent") stay the same; only the products listed narrow for a mandate with an allowlist. Proposed as allowed under D39, for the team to confirm.
- Empty list: a mandate cannot hold `[]` (§1; create and `PATCH` both refuse it). If one were stored by hand, the search matches no product.
**Affects.** contracts.md §5 (two bullets and "Run step"). Frontend: no new field or route. LLM service: no change, though its agent may now trust that every result is from an allowed seller.

## C38. A run's end and its final event commit together [draft]

**Gap.** §5 "Events stream" says events are stored with the run (D15), and "After a drop" says `latest_run` and `run_events` "hold the same facts", but neither says that a run's final event is stored by the time `latest_run` shows the run ended. Core ended the run (`complete_run`, its own commit) and only then appended `run.completed` as a separate commit; the failure path did the same with `fail_run` and `run.failed`. A reader between the two commits saw `latest_run.state` ended and no final event. `test_events_resume_after_last_event_id` hit this once in CI on 3d2a3a5 (4 events, not 5). The stream itself had no gap: it closes on the final event, not on run state, so it kept polling and sent the event later.
**Proposal.**
- A new §5 "Events stream" bullet after "On connect": "A run's end and its final event commit together: once `latest_run.state` is `completed` or `failed`, that run's `run.completed` or `run.failed` is stored, so a reconnect with `Last-Event-ID` sends it."
- Freeze (D39): no field, event or route changes shape. A run whose final event can't be stored now stays `running` instead of showing ended with no final event; the stream stayed open in both cases.
- Lock order: each end path locks the mandate `FOR KEY SHARE` before the run row (C27's mandate-first order), so a `/run` sent while a run ends either waits for it and gets 202, or makes the end wait and gets 409 `run_in_progress`, and never deadlocks with it.
**Affects.** contracts.md §5 (one bullet). Frontend: nothing. LLM service: nothing.

## C39. A failed confirm cart blocks and watches; no payment while a run is in progress [draft]

**Gap.** Two run endings contracts §4 "Runs and watching" marks "Accepted for now; fix queued before the demo". (f) A confirm run whose check fails (verdict `fail`) ends `awaiting_approval` with `cart_approval_options` null and no watch: it waits on an approval `/approve-cart` always refuses (`verdict_fail`, §4 "Approval record"; D39 "Failed carts"), and C28 (i) asked for an outcome that does not wait on it, suggesting `blocked` for both modes. (d) A run that finds its mandate in a non-`APPROVED` status other than revoked or expired fails `internal_error`. The only route there: `/approve-cart` pays the latest cart (§5) without looking at runs, so approving run 1's cart while run 2 is working moves the mandate to `FULFILLING`, and run 2's next stop check fails it; if the move landed after pricing, run 2 would record a second cart on a paid mandate.
**Proposal.**
- A confirm run whose verdict is `fail` ends `completed`/`blocked`, reason null, like an autonomous run that is not `pass`, and keeps watching (C22 unchanged: watching is `APPROVED`, not expired, latest run `no_match` or `blocked`). A confirm run with `pass` or `exception` still ends `awaiting_approval`. The stop check before the outcome still runs, so a revoked or expired mandate ends `stopped`.
- `/approve-cart` refuses 409 `run_in_progress` while the mandate has a run in state `running`, read under the mandate lock it already takes (`FOR UPDATE`), after the idempotency replay (a stored success still replays), the state and expiry checks and the mode check, before the cart checks. Nothing is written on this refusal. Autonomous checkout is unchanged: it runs inside its own running run.
- So a run never finds its mandate moved by a route: it can find only `APPROVED`, `REVOKED` or `EXPIRED`. A status no route can produce (only a hand edit of the database) still fails the run `internal_error`, an invariant broken.
- `/run` while the latest run ended `awaiting_approval` (mandate `APPROVED`) starts a new run, which replaces the latest cart, as §5 says today; re-running for a different cart is a real use, and the page's "Run agent again" button relies on it. `/run` on a `FULFILLING` mandate stays 409 `not_allowed`.
- contracts §4 "Runs and watching": `blocked (autonomous, verdict not pass)` becomes `blocked (autonomous with verdict not pass, or confirm with verdict fail)`. The two "Accepted for now; fix queued before the demo" bullets (C32 d, f) are replaced by: "A confirm run whose check fails (verdict `fail`) ends `blocked` and keeps watching (C39)." and "`/approve-cart` refuses while a run is in progress, so a run never finds its mandate moved by a route; a status no route can produce fails the run `internal_error` (C39)."
- contracts §5 `/approve-cart` row: add "Refuses while a run of the mandate is in progress (`run_in_progress`), read under the mandate lock." The §5 error table's `/approve-cart` 409 list gains `run_in_progress` to match.
- Freeze (D39): both are frontend-visible. A value the page already handles (`blocked`) now shows for a confirm run whose check fails, and an existing reason (`run_in_progress`) comes from a route that did not give it. Proposed as allowed under D39, for the team to confirm, as C37 was.
**Affects.** contracts.md §4 "Runs and watching" (one outcome line, two bullets replaced), §5 (`/approve-cart` row and its error-table line). Frontend: nothing must change in Core mode: `runMessage`'s `blocked` text ("The last cart failed or could not be verified. Watching for a price drop ...") fits, the fail callout in `CartReview.jsx` already says the cart cannot be approved, `canApproveCart` already hides the approve button while a run is in progress, and `api/errors.js` already has a `run_in_progress` message. Should change, for the frontend owner: `api/mock.js:296` should end a confirm run with a failed verdict `blocked`, so mock mode matches Core; `lib/purchase.js:20`'s failed-verdict text under `awaiting_approval` becomes unused. Not built here. LLM service: nothing.

## C40. Product photos: an `image_url` on catalog variants and order items, served by Core [draft]

**Gap.** The frontend's `ProductVisual` shows a variant's `image_url` and draws an outline without one. The product shape (§5) has no such field, and the order item's `image_url` is "`null` until catalog images are imported" (§6), with no route that serves a photo. The prepared catalog names each photo `images/<first 3 digits>/<article_id>.jpg`, and every variant id holds its article (Conventions), the demo trap's `var_demo_<article>_<size>` included.
**Proposal.**
- §5 "Product": each variant gains `"image_url": string | null`: `/api/catalog/images/<article_id>.jpg` when Core has that variant's photo, `null` when it has none, the same type as the order item's field (§6). The product itself carries no `image_url`; the page falls back to `variants[0]`, and a product shown with `variants: []` draws an outline.
- §5 table, a new row: `GET /catalog/images/{article_id}.jpg` → the JPEG (`image/jpeg`), or 404 `not_found` when the name is not exactly 10 digits plus `.jpg` (checked before any file is read; the path is built from the digits only) or Core has no such file. No `X-Demo-User`: a browser `<img>` cannot send it. The photos are catalog data, not business data. "Who is calling" gains it next to `/health` and `/webhooks/stripe`.
- §6 order view: "`image_url` is `null` until catalog images are imported" becomes "`image_url` is the variant's photo URL as at checkout, `null` when Core had none then; like the rest of the item, it does not change afterwards".
- The URL starts `/api`, the frontend proxy's prefix (`frontend/vite.config.js` strips it), so Core's URL is right only behind that proxy. Core writes it as a constant.
- Unchanged: the agent's search results and the run step's `results` (what the agent was sent, C23, C37) carry no `image_url`, and the cart (§2) is hashed and stays as it is.
- Freeze (D39): the variant field is a new field, always present and possibly `null`, which no existing reader of the product shape can break on, and the image route is a new route that changes no other route (D41, proposed). The order item's field keeps its type; it now carries a value where it was always `null`. Proposed as allowed under D39, for the team to confirm.
**Affects.** contracts.md §5 ("Who is calling", the table, "Product") and §6. Frontend: nothing has to change; `ProductVisual` already reads `variant.image_url` and accepts a root-relative URL. LLM service: nothing.

## C41 — Let an agent end an exhausted search without using all 12 steps [draft]

**Gap.** §5 permits only `search` and `pick`; §4 defines `no_match` after 12 steps
with no accepted pick. The LLM owner cannot implement the requested early end
without changing Core's protocol. Returning a failed/empty pick or a provider 503
would misrepresent normal no-match as a rejection or outage. Repeated bounded
empty searches currently need no further model calls, but still consume Core
steps and catalog requests.

**Proposal for Core review (not implemented).** Permit the flat proposal
`{"kind":"no_match","rationale":"No further useful permitted search is known."}`.
Core records this as an accepted agent step with empty results/rejections, runs
its usual revoke/expiry stop check, then ends with the existing `no_match` outcome
and watch behavior. It must not price a cart, judge, approve or move funds. The
proposal means the agent stopped this run, not that the entire catalog has been
proven empty. Core keeps the 12-step cap as a fallback, and provider failures keep
their existing `llm_unavailable` behavior with no scripted fallback.

**Status.** Draft only. The LLM service still emits only `search`/`pick`, and Core
has not been changed. Add Core event/outcome/watch/no-payment tests before enabling
the proposed kind; then add it to the LLM output union and live checks together.

**Affects.** contracts.md §4 (run outcomes) and §5 (allowed agent proposals), Core
orchestrator and LLM agent. Existing frontend step fallback can display an unknown
kind; a friendly no-match label would follow agreement.

## C42. Bounded provider retries and coordinated LLM call timeouts [draft]

**Rollout update (2026-10-31).** The Core owner accepted C42 and merged the 50 s
Core timeout plus connection-pool release in PR #63. The LLM follow-up enables
the 45 s default/example and 50 s live-check/preview clients. The draft text and
initial implementation status below are retained as history; they describe the
earlier 18/20 s deployment, not the new defaults. Updating the formal contract
remains with the Core owner; no API shape changes are introduced here.

**Gap and observations.** Core never retries an LLM error (contracts §5), but the
contract does not distinguish a provider retry inside one LLM call from retrying
an agent step in Core. Only the LLM service sees Groq's HTTP 429 and `Retry-After`.
On 2026-10-31, service logs showed chat waits of 24 s and 9 s; both became
`llm_unavailable`. Earlier explicit live checks observed up to 31 s; this branch's
isolated 45 s live check observed and recovered waits of 9, 35 and 34 s with the
real 42-color vocabulary. **35 s is the largest observed wait so far**, not a
guaranteed maximum. The LLM's default scheduling budget is
18 s and Core currently uses a 20 s HTTPX timeout. The old provider policy also
required a full 12 s network window after the wait, unnecessarily refusing a 9 s
wait even when a quicker valid response could fit. Refreshing a page does not
reset the provider quota. An `invalid_response` is a separate validation failure,
not proof of a 429, and is not solved by extending these timeouts.

**Proposal for Core review; no formal contract edit or Core implementation here.**

- Add a §5 "Core ↔ LLM service" retry/timeout note: retries of transient provider
  429s happen only inside the LLM service, before it returns one result to Core.
  The same provider policy covers `/parse` (legacy and collect), `/judge` and
  `/agent/step`. Core does not re-send the logical call or re-run the step.
- At most two retries per completion (three attempts). A collection reply repair
  may be another completion, but it shares the endpoint's ORIGINAL deadline;
  neither repair nor a retry resets the budget. Each new endpoint call gets a new
  budget. Each retry re-sends the same completion payload, not the whole agent
  run or earlier chat turns.
- Honor the complete valid `Retry-After` (seconds, including fractional seconds,
  or HTTP date). When absent, use bounded 1 s / 2 s backoff. An invalid present
  header, an oversized request, or exhausted daily quota does not trigger a
  retry. Authentication errors, other HTTP errors, transport timeouts and invalid
  model output retain their existing failure handling.
- Schedule a retry only when the whole wait plus a useful request window fits
  the remaining scheduling budget. The provider reserves `min(1 s, configured
  network timeout)`, and clamps the next attempt's operation timeouts to the
  remaining budget. Never shorten Groq's requested wait or send an attempt after
  the deadline. This permits quick recovery after a 9 s wait under the existing
  18 s budget; it does not promise recovery for every wait or model response.
- Proposed coordinated demo profile: LLM scheduling budget **45 s**, per-operation
  Groq timeout **12 s**, Core → LLM timeout **50 s**, frontend collection/creation
  request deadline **60 s**. Core's allowance applies to EACH LLM call, including
  collection, legacy parse, judge and every agent step, not the whole 12-step run.
  Run/events remain asynchronous under their existing contract.
- HTTPX timeouts bound connect/read/write/pool operations, not a strict aggregate
  wall-clock duration. The LLM checks its monotonic budget before attempts and
  after responses; Core must retain bounded waiting/failure handling. Do not
  describe either HTTPX setting alone as a guaranteed hard wall-clock deadline.
- Exhausted retries, an excessive wait or an invalid response still return the
  existing `503 {"detail":{"reasons":["llm_unavailable"]}}` from the LLM service.
  Core preserves the existing endpoint-specific fail-closed behavior: an agent
  outage fails the run; soft judge failures follow the existing exception rules.
  No scripted fallback, fabricated answer, new error code, or provider body/
  `Retry-After` propagation to the frontend. No payment follows an agent failure.
  Existing expiry/revoke checks still run after slow calls before checkout.

**Core owner checklist.**

1. Review the policy and 45/50/60 s profile. Raise `LLM_TIMEOUT_S` from 20 to 50 s
   in `core/src/core/app.py`, or expose a validated setting with an explicit demo
   profile. Make every Core → LLM adapter use it; do not add a Core retry loop.
2. If configurable, wire the setting into Compose/native setup and document it;
   changing a local `.env` cannot affect today's hard-coded constant. Reject
   invalid/non-finite/non-positive values rather than silently disabling limits.
3. Test delayed valid JSON after 20 s but before 50 s through collect, legacy
   parse, judge and agent calls. Also test timeout/error/invalid JSON still fail
   closed with existing public shapes, and an outage cannot create a cart payment.
   Keep revoke/expiry protection while a slower agent call is in flight.
4. Coordinate deployment: Core first permits 50 s, then the LLM owner enables
   `GROQ_CALL_BUDGET_SECONDS=45` and recreates the LLM container. Recreate/restart
   Core as its change requires. Frontend already permits 60 s for collection and
   creation (PR #61); other requests retain their existing limits. Run the real
   multi-turn chat and agent/price-watch scenes together after both changes.

**Implementation status.** This branch improves the LLM provider's use of its
remaining budget and adds fake-transport regression coverage, including the
observed 9/24/31/35 s cases across all four modes. Only a 45 s test profile can cover
the long waits. A separate live check passed all four user turns (black dress →
size M → quantity 1 → cat on top), retained the choices and added the cat soft
requirement. It correctly stayed `needs_input` for the unsupplied budget. This
called collection directly in an isolated container, not through Core; it is not
proof of Core end-to-end success. The checked-in and running LLM default remains **18 s**, and Core
remains **20 s**, pending agreement. No Core source, formal contract, API DTO,
running-service environment, database, purchase or wallet is changed by this work.
The same branch also fixes two independently reproducible collection validation
false positives: repeating an already-confirmed size on an unrelated turn, and
mentioning a confirmed size while asking for a missing budget. These are local
normalization/reply-guard fixes, not permission to accept invalid model output.
Safe internal stage labels now distinguish schema/envelope, size, color,
confirmation and reply failures; the public error stays unchanged. Earlier
production logs lack these labels, so those old errors cannot be attributed to
either case with certainty. C41 remains separate; this proposal does not add a
`no_match` agent kind.

**Affects.** contracts.md §5 (Core ↔ LLM service; a behavioral clarification, no new
route or field). Core HTTP client/setup/tests, LLM provider/tests/configuration,
and deployment documentation. Proposed as a freeze-compatible clarification for
the Core owner/team to review, not an accepted team decision.

**References.** [Groq rate limits](https://console.groq.com/docs/rate-limits),
[HTTPX timeout semantics](https://www.python-httpx.org/advanced/timeouts/).
