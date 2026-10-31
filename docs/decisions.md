# Decision log

Design decisions for Closed-Loop Intent Checkout, including the options we said no to. Each entry: what was decided, why, what was rejected, and what would make us revisit it. Newest decisions are appended at the bottom; a reversed decision is marked [superseded] with a pointer to its replacement, never deleted.

Status tags: [decided] agreed · [proposed] recommended, awaiting team agreement · [open] not yet decided · [superseded] replaced by a later entry.

Shapes and endpoints live in [`contracts.md`](contracts.md); this file holds the reasoning behind them.

---

## D1. Product shape: a marketplace with a built-in wallet [decided 2026-09-16]

**Decision.** Build a marketplace that owns its catalog, checkout, wallet and escrow, not a standalone wallet app.
**Why.** The intent check needs the catalog as ground truth (to check *what* is bought), and escrow needs control of the money flow. A standalone wallet sees only merchant and amount, which is exactly the limit of payment networks this project argues against.
**Rejected.** Standalone wallet: it would turn the non-goals (agent identity, outside merchants) into the whole project.

## D2. Frontend: React [decided]

**Decision.** React, built with Vite.
**Why.** Required by the course.

## D3. Backend language: Python (FastAPI) for both services [decided 2026-10-04]

**Decision.** Core API and LLM service are both FastAPI. The frontend generates its TypeScript types from Core's OpenAPI spec.
**Why.** One backend member knows no TypeScript; the LLM and eval tooling is Python-first; FastAPI generates the API spec the frontend types come from. The course teaches Node, but the professor confirmed there is no backend requirement.
**Rejected.** Node/TypeScript backend: shares types with React natively, but leaves one member unable to work in the backend.
**Revisit if.** Grading turns out to reward the taught stack.

## D4. Core is one application, not microservices [decided 2026-10-04]

**Decision.** Intent store, rules, catalog, ledger, fulfilment simulator and orchestrator are modules inside one Core application with one database.
**Why.** Checkout must be one atomic database transaction: cart hash matches, mandate moves to FULFILLING, wallet is debited into escrow, all or nothing. Split across services with separate databases, that needs a saga (each step with a compensating undo), which is a week of work and a debugging tax with no benefit for three people and one deploy.
**Rejected.** A service per module.
**Revisit if.** Independent teams need independent deploys, or one part needs to scale separately.

## D5. The LLM service is a separate process [decided 2026-10-04]

**Decision.** Parsing, the agent and the judge run in their own service with no database access and no credentials for Core or the wallet.
**Why.** (1) **Safety boundary:** listing text is seller-written, untrusted input that goes into model prompts. A process with nothing to act on can be fooled into a bad answer but cannot move money; the boundary is enforced by what the process can reach, not by code discipline. (2) **What we evaluate is what we ship:** the eval harness calls the same `/judge` endpoint the product uses. (3) **Failures stay contained:** a slow or failing provider degrades soft checks to `exception` while the rest of Core keeps working.
**Rejected.** LLM code as a module inside Core: simpler to deploy, but the untrusted-input code would share a process and credentials with the ledger.
**Cost accepted.** A second deploy, a network hop, a contract to keep in sync.

## D6. Core runs the agent loop; the agent never calls Core [decided 2026-10-04]

**Decision.** Core calls `/agent/step` with the history so far. The LLM service returns a proposed action as data, either "search with these parameters" or "pick this variant and quantity". Core checks it against an allowlist and a step cap, runs the search itself, logs it with `actor: agent`, and calls again.
**Why.** The earlier design had the agent call Core's search with a token. That put a credential inside the untrusted process (D5's boundary became a permission check instead of no path at all), created a two-way dependency, and made the agent's own self-reported trace the record of what it did. With Core running the loop, the LLM service needs no credentials, the dependency points one way, and Core records every agent action firsthand.
**Rejected.** Agent-side tool loop with a callback into Core's search.
**Cost accepted.** About a day of extra work for the LLM owner; an off-the-shelf framework's tool loop cannot be used as-is.

## D7. The orchestrator is plain code, not an agent [decided 2026-10-04]

**Decision.** A deterministic orchestrator in Core runs the fixed procedure: agent loop (capped) → price the cart from the database → rules + judge → combine verdicts → checkout or wait for review. The agent makes judgment calls only inside the first step.
**Why.** If a model ran the procedure, whether the check runs and whether money moves would depend on the model choosing to do it. The gate would sit inside the thing it gates.
**Rejected.** Agent-as-orchestrator (the model calls check and checkout as tools).

## D8. Database: Postgres [decided 2026-10-04]

**Decision.** One Postgres database for catalog, mandates, ledger, logs, jobs and the verdict cache.
**Why.** The ledger needs real transactions and row locks (`SELECT … FOR UPDATE`). JSONB stores mandates and verdicts without a migration each time the shape shifts. Full-text search now and `pgvector` later cover search without a separate search engine. Unique and check constraints enforce guarantees in the database (duplicate-safe Stripe webhooks, no negative amounts).
**Rejected.** MongoDB (taught in the course): has multi-document transactions, but a double-entry ledger is relational by nature. SQLite: one writer at a time, awkward to deploy; fine only for local dev. MySQL: workable, weaker JSON and vector support.
**Revisit if.** Search load grows enough to compete with checkout for the database.

## D9. No API gateway [decided 2026-10-04]

**Decision.** Core's API layer is the only public entry point. The LLM service is internal and never exposed.
**Why.** A gateway earns its place when many services face many clients and need shared auth, rate limits and routing. We have one client and one public service. Stripe is an external dependency, not one of our services: Core calls Stripe's API outbound, the card form talks to Stripe directly, and Stripe's webhook enters through Core's API layer, verified by signature.
**Revisit if.** A second public service or a third-party client appears.

## D10. Cache: judge verdicts only, in Postgres [decided 2026-10-04]

**Decision.** Cache judge verdicts in a table keyed by a hash of (constraint text, product text, model, prompt version). No Redis.
**Why.** Reruns cost nothing; the same cart gets the same verdict (eval determinism, dispute replay); the demo scenarios survive a slow network or provider. The prompt version is in the key so a prompt change cannot serve stale verdicts. Separately, the verdict an order was checked under is stored with the order and never recomputed.
**Rejected.** Redis: no workload here needs it. Caching catalog search: not a bottleneck.

## D11. Payment: Stripe for wallet top-up only, for now; escrow is our own ledger [decided 2026-10-04; scope open to growth; seeding refined by D38]

**Decision.** Stripe test mode handles top-ups (Payment Element + PaymentIntent + a signature-checked, duplicate-safe webhook that credits the ledger). A setting seeds balances instead, as the demo-day fallback. Escrow, release and refund are entries in our own double-entry ledger.
**Why.** Stripe sits outside the thesis: the check, the hash binding and escrow all happen in our database. Top-up proves real money can enter; everything after is ours.
**Not chosen for now.** A card hold per order (drops the wallet; card holds expire after about 7 days, which may be shorter than a delivery window). Stripe Connect (real held funds and seller payouts; a week or more of work).
**Revisit if.** Core is ahead of schedule. Top-up only is the floor, not a cap: the Core owner may widen the Stripe scope based on progress and time. Which extension, and what it would displace, is decided then and recorded as a new entry. If the schedule slips instead, Stripe is still the first cut (the seeded-balance fallback).
**Note.** In production, wallet balances are regulated stored value (in Singapore, the Payment Services Act and a MAS e-money licence), so a licensed processor would hold the funds; we model the ledger.

## D12. Ledger: append-only, double-entry [decided 2026-10-04; invariant refined by D38]

**Decision.** Every money movement is one entry moving an amount from one account to another (`stripe_in`, `wallet:<user>`, `escrow`, `seller:<seller>`). Balances are sums, never a stored column.
**Why.** Escrow needs to know where every dollar is (spendable, held for an order, owed to a seller). Disputes need the history. A balance column can be overwritten without a trace; an append-only log cannot.
**Invariant (tested).** All account balances sum to the total ever topped up. If not, money was created or destroyed.

## D13. Concurrency: row locks + state check + idempotency keys [decided 2026-10-04]

**Decision.** Checkout and approval lock the mandate and wallet rows inside the transaction, re-check the mandate state after acquiring the lock, and accept a client-generated idempotency key on approve and checkout calls.
**Why.** The lock makes concurrent requests take turns; the re-check makes the second one see the first one's result; the idempotency key makes a retried request return the original success instead of an error.

## D14. No stock reservation [decided 2026-10-04]

**Decision.** No reservation holds. If stock or price changed since the check, checkout fails: the price is part of the cart hash, and the stock check runs inside the checkout transaction.
**Why.** Synthetic stock and single-user demos make overselling a non-issue; holds would need expiry and cleanup.
**Revisit if.** Many concurrent buyers compete for the same items.

## D15. Long runs: a job table in Postgres, not a message queue [decided 2026-10-04]

**Decision.** `/run` inserts a job row and returns immediately. A background worker runs the orchestrator and appends progress events to the job. The progress stream reads from the table, so a reconnecting browser resumes from the last event it saw.
**Why.** Survives reconnects and restarts, doubles as the agent's audit trail, and adds no infrastructure.
**Rejected.** Redis/Celery queue: needed only at a volume we don't have.

## D16. Expiry is checked on every transition, not by a timer [decided 2026-10-04]

**Decision.** Any transition first checks `expires_at` and moves the mandate to EXPIRED if it has passed.
**Why.** No scheduler to run, and no window where an expired mandate can still be paid.

## D17. Prompt injection: limited by architecture, measured by eval [decided 2026-10-04]

**Decision.** Four layers. (1) The boundary (D5, D6) means a fooled model cannot act. (2) Hard constraints are checked in code against structured catalog fields, so listing text cannot talk them round. (3) Soft constraints stay exposed: the judge reads seller text. Mitigations: listing text is passed as clearly marked data with structured output, constraint types the judge handles badly move to code checks, and the review screen shows the quoted evidence in confirm mode. (4) Escrow is the backstop: a purchase the judge got wrong is refunded on a delivery mismatch.
**Measured by.** Injected listings are included as traps in the eval set.
**Not claimed.** That injection against the judge is prevented. Architecture caps what a fooled model can do; it cannot stop the model being fooled.

## D18. Dataset: H&M with a generated layer [decided 2026-10-04]

**Decision.** Catalog from the H&M Personalized Fashion Recommendations dataset (Kaggle), 300–1,000 products in 2–3 apparel categories. A generated layer adds price, sizes, stock, seller and planted near-miss traps with known answers. Traps are generated by a different model family from the judge.
**Why.** Least cleaning of the candidates (flat CSV, colour variants built in, fabric in the description). Depth per category matters more than catalog size: the check only shows its value when near-misses exist.
**Rejected.** DummyJSON (about 8 products per category, no variants; kept as a dev stub only). ABO (clearer licence, more cleaning, less apparel). Pure synthetic data (too clean, and the judge would grade text in its own phrasing).
**Licence.** Used under the competition's non-commercial academic-research terms. The data is never committed; `data/scripts/` downloads it.

## D19. STePS demo shows the idea; evals come after [decided 2026-10-04; scenario list superseded by D40]

**Decision.** The Nov 11 demo is three scripted scenarios (happy path; trap blocked in autonomous mode; trap flagged on the confirm-mode review screen). Offline eval, judge agreement and the usability test run after STePS and land in `eval/` before Nov 22.
**Why.** The repo is the graded deliverable (no write-up), so `eval/` is where the thesis gets tested; but the showcase needs the idea demonstrated, not the numbers.

## D20. Demo hosting: localhost [decided 2026-10-04]

**Options.** Run from localhost on the demo laptop (free; passkeys work on localhost without HTTPS) vs a deployed instance (free tiers exist but may sleep and cold-start; passkeys are tied to the domain they were registered on).
**Decision.** Demo from localhost on the demo laptop, with passkeys registered there. A deployed instance only if someone needs to try it remotely.

## D21. Dev database: Postgres in Docker; our own code runs natively [decided 2026-10-04] [superseded by D34]

Superseded by D34 (2026-10-14).

**Decision.** Each member runs Postgres with pgvector in one Docker container (`pgvector/pgvector:pg16`, port 5432). Core, the LLM service and React run directly on the machine (`uvicorn --reload`, `npm run dev`). A full `docker-compose.yml` for the whole system is deferred to early November and built only if the demo or the professor needs a one-command start.
**Why.** Postgres with pgvector is the one piece that is painful to install natively and drifts across three machines; one container makes it identical everywhere. Running our own code outside containers keeps reloads fast and avoids learning container tooling under deadline. Not deploying (D20) removes the main reason to containerise everything.
**Rejected.** Everything in Docker from day one (heavier on Windows, slower edit loop). A hosted free Postgres such as Neon or Supabase (no install, but needs internet, three people share one set of test data, and it breaks a fully local demo). Native Postgres installs (three setups, version drift).
**Revisit if.** The demo laptop or the professor needs a one-command start, which brings the full compose file forward.

## D22. Expiry applies only before payment [decided 2026-10-07; refines D16]

**Decision.** Expiry (D16) is checked only on transitions out of DRAFT, REGISTERED and APPROVED. After checkout the mandate is FULFILLING with money in escrow, and delivery, dispute or revoke-before-shipment decide the outcome. The boundary is `now >= expires_at`: the exact instant is expired.
**Why.** D16's own reason ("no window where an expired mandate can still be paid") is about payment, and a FULFILLING mandate has already paid. Expiring it would make it terminal and leave the escrow with no move that can release or refund it. `>=` matches how a user reads "valid until 08:00" and the JWT `exp` convention; the point is that every comparison uses one rule.
**Rejected.** Expiry on every non-terminal state, as D16 first read: strands escrowed money.

## D23. Confirm-mode approval is a stored record checked at the gate [decided 2026-10-07]

**Decision.** `/approve-cart` writes an approval record with the raw passkey assertion, only after verifying it. Checkout's confirm branch requires a record whose `intent_id` matches the mandate and whose `cart_hash` matches the cart being paid for (contracts section 4).
**Why.** `checkout_hash` has two writers (the autonomous check-pass and `/approve-cart`). If it alone were the approval, a `/run` bug that wrote it without looking at the mode would pay a confirm-mode cart with no passkey, silently. With the record, the gate refuses: no approval record exists. The cart includes `intent_id`, so an approval cannot be replayed under another mandate. Keeping the raw assertion makes the cart approval re-verifiable in a dispute, as the mandate's signature already is.
**Rejected.** `checkout_hash` alone as the approval: safe only if no other path writes it in confirm mode, which the gate cannot check. Storing the record without checking it at the gate: pays the cost and keeps that weakness.
**Cost accepted.** One table (or columns), one writer, and one gate check that mirrors the autonomous verdict check.

## D24. Catalog scope from the dataset fit check [decided 2026-10-08; refines D18]

**Decision.** Three categories, adults only, with label noise filtered. `product_type_name` in Trousers, T-shirt and Dress; `index_group_name` in Ladieswear, Menswear and Divided. Rows whose description opens as another garment are dropped (3.0% of adult Trousers: jumpsuits, leggings, dungarees, shorts; 0.5% of Dress), and the dropped list goes to the LLM owner as candidate traps. The rest is sampled down to D18's 300–1,000 products.
**Why.** A fit check of H&M `articles.csv` against what the check needs. Baby/Children (1,648 of 4,701 Trousers products) needs a different size set. Mislabelled rows would make the hard `category` check wrong on real listings; reusing them as traps keeps every near-miss deliberate and labelled (D18). Supply is ample: adult Trousers alone has 2,890 products.
**Finding that shapes traps.** Every colour variant of a product shares one description (100% of multi-colour products). Colour near-misses are therefore caught only by the hard `color` check, never by the judge; soft near-misses (cotton vs cotton blend) must come from different products with similar wording.
**Rejected.** Keeping Baby/Children (a second size set for no gain in the check). Keeping mislabelled rows in the catalog (unlabelled near-misses that the eval would score as ordinary products).

## D25. Several items from one seller per cart (C7) [decided 2026-10-12]

**Decision.** A mandate holds 1 to 3 item slots, each with its own `hard` and `soft` constraints, plus a mandate-level `max_total`. A cart has exactly one item per slot, all from one seller, and each cart item names its slot. The agent's `pick` covers the whole cart; Core rejects a malformed pick before pricing it, returning every failing reason in a fixed order (`unknown_variant`, `unknown_slot`, `duplicate_slot`, `unfilled_slot`, `qty_mismatch`, `mixed_sellers`). `qty` is required per slot. `max_price` is per unit (`unit_price <= max_price`). Every signed mandate has a spending ceiling: `max_total` may be `null` only if every slot has a `max_price`, enforced at `/register` (`unbounded`). The agent gets at most 12 steps, and rejected proposals count. Contracts sections 1–5.
**Why.** An outfit ("trousers and a tee, about $100") could not be written as one `hard` block, and a single `max_price` did not say whether it was per item or for the cart. One seller keeps one cart as one order: one escrow hold, one delivery, one all-or-nothing dispute, so the lifecycle (section 4) is unchanged. Soft constraints sit inside their slot so the judge gets exactly the constraints for the item it reads, with no "applies to all" rule to explain; a constraint for every item is copied into each slot. The slot is part of the cart hash, so the paid cart records which item was checked against which constraints, which a dispute needs. Malformed picks are rejections, not verdict rows: a cart with a missing or doubled slot is not a candidate, so the user is never asked to approve one, and the agent learns why and can try again. All failing reasons come back, in a fixed order, so one retry can fix them all and the response is the same on every run. With `qty` enforced by `qty_mismatch`, a `hard.qty` verdict row could only pass, so it was dropped. The ceiling is checked at `/register`, not on create or edit, so a parse with no price leaves the user a draft to fix rather than an error. Three slots cover an outfit, and the catalog has three categories (D24); one fixed cap is easier to test and explain than one that scales with slots, and counting rejections stops a confused agent looping.
**Rejected.** Several sellers per cart: splits one intent into several orders, which the single lifecycle cannot represent, and needs partial escrow release. A mandate-level `soft` list tagged with a slot: smaller change, but less clear than slots that hold their own constraints. Core guessing which item fills which slot: two slots of the same category ("a black tee and a white tee") have no single right answer. One pick per slot across steps: Core would hold a half-built cart, `unfilled_slot` would be known only when steps ran out, and an early pick could commit to a seller that cannot fill the later slots. `max_total` always nullable: allows a signed mandate with no limit on spending. `max_total` always required: makes the user state a single item's budget twice.
**Not checked.** Whether the items "go together as one look"; only each item's own constraints are checked.
**Revisit if.** Several sellers per cart becomes a requirement, which needs one order per seller and a lifecycle that can hold several.

## D26. Set-valued lists are sorted by Core; colours are a signed list (C8, colour half) [decided 2026-10-12]

**Decision.** `hard.color` is a list of exact H&M `colour_group_name` values, or `null`. A vague request ("dark colours") is expanded by `/parse` into concrete colours, which the user sees and signs. Every list in a hashed or signed payload is classified: sets (`hard.color`, `seller_allowlist`, any future list-valued `hard` field) are sorted in code-point order and deduped by Core on every write; sequences (`slots`, `soft`, cart `items`) keep their order, with cart items ordered by their slot's position in the mandate. A new list field is not valid until it is classified. Contracts Conventions and section 1. C8's size half stays open (contracts, "Open before the freeze").
**Why.** One exact colour could not express "navy or black" or "dark colours". Signing the concrete list means the user approves exactly which colours count, and Core never decides on the user's behalf what "dark" means. Canonical JSON keeps array order, so two lists with the same members but a different order would sign as different mandates: a signature check failing for no visible reason. That was already true of `seller_allowlist`, so the rule is stated by meaning, once, rather than field by field. Core builds the challenge `/register` returns, so no client ever needs to know the order. Ordering cart items by slot, not by the agent's pick, makes the same pick hash the same every time, which the verdict cache (D10) and "same cart, same verdict" need.
**Rejected.** A `colour_value` field mapped to H&M's `perceived_colour_value_name` ("Dark"): the user would sign a word whose meaning Core decides. Sorting colour lists only: leaves `seller_allowlist` order-sensitive, and each future list field would need its own decision. Sorting every list: reorders `slots` and `soft` away from the user's order on screen. Rejecting unsorted lists instead of sorting them: every client and `/parse` would have to sort correctly.
**Revisit if.** A list whose order carries meaning is needed inside `hard`.

## D27. Passkeys: registration, stored credential, verification, and a demo user switcher [decided 2026-10-14]

**Decision.** A passkey is registered with `POST /passkeys/register/begin` and `/finish`. Core stores a random 32-byte challenge per user, single use and valid 5 minutes; attestation is `"none"`; `py_webauthn` verifies. Core keeps each credential (`credential_id`, `user_id`, COSE `public_key`, `sign_count`, optional `transports`, `created_at`) and never deletes it. RP ID `localhost` and origin `http://localhost:5173` come from Core's settings. User verification is required for registration, `/sign` and `/approve-cart`; Core recomputes every signing challenge from stored data, checks that the credential belongs to the mandate's user, and rejects a sign count that goes backwards unless both counts are 0. `/register` returns the full WebAuthn request options, and `GET /passkeys` lists the user's passkeys. `user_id` comes from an `X-Demo-User` header set by a demo user switcher, never from a request body, and a user may enrol one passkey (`already_enrolled`). Contracts sections 5 and 8.
**Why.** The begin/finish pair is the standard WebAuthn flow, so `@simplewebauthn/browser` and `py_webauthn` produce and read its JSON with no hand-written serialization. The challenge lives in a table because state lives in Postgres (D15), and an in-memory store is wiped by every `uvicorn --reload`. Credentials are never deleted because a mandate signature or approval record (D23) must stay re-verifiable in a dispute. The origin is a setting so D20's fallback deployment changes configuration, not code. A signed mandate is a standing permission to spend, and user verification is what ties the signature to the account holder rather than to whoever is at the keyboard; every demo device supports it. The switcher is the cheapest honest choice: the thesis needs money to move only on a passkey signature from the mandate's user, not a login. Without the one-passkey rule, picking another user's name and enrolling a passkey would let anyone sign for them; with it, that works only for a user who has not enrolled yet.
**Rejected.** A challenge made by the client (the server could not tell a response is fresh). An in-memory challenge store. Taking the origin from each request's `Origin` header (checking the browser against itself protects nothing). User verification "preferred" (an unlocked laptop could sign a spending permission with one tap). Passkey login with a session cookie (sessions, cookies and CSRF protection: days of work outside the thesis). The switcher without the one-passkey rule (makes the `wrong_user` check meaningless).
**Demo limit.** Anyone can enrol a user who has no passkey yet; the switcher does not authenticate.
**Revisit if.** The app is deployed for people other than the team, which needs real login; or users need a second passkey, which would be approved with the first (`excludeCredentials` and "any of the user's passkeys" are kept for that).

## D28. Users can set the expiry while DRAFT [decided 2026-10-14; refines D16, D22]

**Decision.** `PATCH /intents/{id}` accepts `expires_at` while DRAFT, as an RFC 3339 timestamp with an offset. Core converts it to UTC, drops fractional seconds and stores `YYYY-MM-DDTHH:MM:SSZ`. If never set, it stays `created_at` + 24 h. `/parse` and `POST /intents` never set it. The allowed range is `now + 1 h <= expires_at <= now + 30 d`, checked at PATCH and again at `/register`, which returns every failing reason. D16 and D22 are unchanged: a passed `expires_at` still means EXPIRED, and only before payment. Contracts sections 1, 4 and 5; the reference hashes are unchanged.
**Why.** A fixed 24 h blocks the price-watch use case, where the user wants the agent to wait for a sale that may be weeks away. A signed mandate is a standing permission to spend, so it needs a maximum; 30 days covers a monthly sale cycle. The minimum leaves time to sign, run and review. Both bounds are measured from the time of the check, so they bound the signed permission, not the draft's age. `/register` checks again because a draft can sit until a time that was valid at PATCH has passed, and because the default is checked nowhere else. Core converts the time itself, so the signed bytes never depend on how a client wrote it.
**Rejected.** A fixed 24 h (blocks the price watch). Bounds measured from `created_at` (a draft that sat for days loses that time from its signed lifetime). A duration field (its meaning depends on when PATCH arrives, and the user is shown a date anyway). Requiring the signed format from clients (JavaScript's `toISOString()` writes `.000Z`). A check at `/sign` (a REGISTERED mandate cannot be edited, so the user could only revoke it).
**Revisit if.** A use case needs a permission longer than 30 days.

## D29. One size set for all three categories [decided 2026-10-14; refines D18, D24]

**Decision.** The generated layer gives Trousers, T-shirt and Dress one size set: `XS`, `S`, `M`, `L`, `XL`. `hard.size` must be one of them; any other value is a 422 that lists them, as for `color`. C8's size half (a height/weight chart) stays open. Contracts section 1.
**Why.** D24 keeps adults only, so one letter set fits every category in the catalog. Checking the value on write stops a mandate like "size Medium" from being signed and then matching nothing.
**Rejected.** A set per category (no category in D24 needs a different one). Leaving `hard.size` unchecked (a typo becomes a signed mandate no cart can fill).

## D30. The trap file holds no H&M text [decided 2026-10-14; refines D18]

**Decision.** A committed trap stores `original_sha256` and an `edit` (`start`, `end`, `text`) instead of the original and planted text. At import the original is read from `articles.csv` (the lowest `article_id` of the `copied_from` product), checked against the hash, and the edit is applied. Contracts section 7.
**Why.** D18 commits no dataset files, and a trap carrying `planted` would still hold a paragraph of H&M's description with a few words swapped. With a hash and an edit, the file holds only the generated words, and a changed dataset fails loudly at import instead of planting a garbled trap. D24 found `detail_desc` identical across a product's colour variants; taking the lowest `article_id` makes the lookup give the same row every time for any field.
**Rejected.** Dropping only `original` (`planted` still carries H&M's text). Keeping both fields (puts dataset text in git).

## D31. An empty `seller_allowlist` is invalid [decided 2026-10-14; refines D26]

**Decision.** `seller_allowlist` is `null` (any seller) or a non-empty set; `[]` is a 422, the same as an empty `color` list. Contracts section 1.
**Why.** A client may send `[]` meaning "no filter" and sign a mandate no cart can fill, and a later `if allowlist:` check would read `[]` as any seller. Two meanings for one value is a bug waiting in both directions; `null` is the only way to say "any seller".
**Rejected.** Treating `[]` as `null` (hides a client mistake, and keeps two spellings for one meaning).

## D32. No height/weight size chart in the demo [decided 2026-10-14; refines D26 (C8), D29]

**Decision.** C8's size half is cut. The user picks a size from `XS`–`XL` directly (D29); `/parse` does not convert height or weight into a size. Contracts "Open before the freeze".
**Why.** It is the most expensive open item, it touches `/parse` and the brief form, and it has nothing to do with checking the cart.
**Rejected.** Keeping it for the demo.
**Revisit if.** User testing shows people can't pick a size without it.

## D33. Approving the cart is the acceptance of its exceptions [decided 2026-10-14]

**Decision.** The review screen shows every `exception` constraint, and the passkey approval of the cart covers them; there is no separate accept step. A cart approved that way and delivered ends `COMPLETED_WITH_EXCEPTIONS`. Contracts section 4.
**Why.** A dispute over an exception the user approved is out of demo scope, and a per-exception step adds a screen element and a stored record for a case the demo doesn't test.
**Cost accepted.** The stored approval proves the user approved this cart, not that they saw each exception.
**Rejected.** A per-exception accept step.
**Revisit if.** Disputes over an exception the user approved come into scope; the cheaper fix then is to include the list of exceptions in the signed approval.

## D34. Dev setup: the compose stack is the team standard and the demo start [decided 2026-10-14; updated 2026-10-19; supersedes D21]

**Decision.** The compose setup from PR #6 is the team standard and the demo start: `make up`. Default mode publishes only the frontend; Postgres is internal at `db:5432` and Core at `core:8000`. `make env` generates a database password in the ignored root `.env`; Compose has no default password. Native development is opt-in through `compose.native.yaml` (`make native-up` or `make native-core`), with backend ports bound to localhost. Existing volumes use `make db-password` to update the role and local configuration without deleting data. [Setup commands and checks](setup.md).

**Why.** The stack is already built and the team uses it. Source mounts preserve reload, and native development remains possible. Tested 2026-10-14, LLM could connect to the host-published DB port using the known default login. Verified 2026-10-19, default mode closes that route: LLM cannot connect to `db:5432` or host ports 5434/8000, and receives no DB credentials. Core and LLM still share their HTTP network; this is not a one-way firewall between those services.
**Rejected.** Keeping D21 (throws away a working setup and leaves the boundary to code alone). All-Docker only (blocks native work, which the Core build loop uses).
**Revisit if.** The build loop can't reach the compose database.

## D35. PATCH sets the allowed stores [decided 2026-10-14; refines D31]

**Decision.** `PATCH /intents/{id}` accepts `seller_allowlist` while DRAFT, with the existing rules: `null` is any seller, otherwise a non-empty set, and `[]` is a 422 (D31). Contracts section 5.
**Why.** The frontend already has a store picker, so leaving the field unset wastes built work. The validation already exists.
**Rejected.** Taking it in `POST /intents` (the frontend sets stores while editing the draft, with the other edits, which `PATCH` already carries).

## D36. `GET /intents` lists the caller's mandates [decided 2026-10-14]

**Decision.** `GET /intents` returns the mandates of the user in `X-Demo-User` and never another user's, each in the full section 1 shape, newest first, without paging. The cart, verdict and log stay on `GET /intents/{id}`. `status` is returned as stored, with a read-only `expired` that Core computes on each read and never saves: `true` when `now >= expires_at` and the status is DRAFT, REGISTERED or APPROVED (D22), otherwise `false`. `GET /intents/{id}` returns the same `expired` with its mandate. The page shows it and compares no times itself. Contracts section 5.
**Why.** The frontend's authorizations page needs it. The full shape avoids a second, summary shape to keep in sync; a mandate has at most 3 slots, so the list stays small. Returning the stored status keeps reads free of writes: expiry is applied on transitions (D16). Computing `expired` in Core keeps the D22 rule (only pre-payment states expire) in one place.
**Rejected.** A summary shape (one more shape to maintain, for no size problem). Applying expiry on read (turns a GET into a write). The page comparing `expires_at` itself (it would mark paid mandates as expired).

## D37. Routes answer only for the caller's own mandates, orders and wallet [decided 2026-10-14]

**Decision.** Every `/intents/{id}` route checks that the mandate's `user_id` is the user in `X-Demo-User`. Another user's mandate returns 404, the same as a missing one. `GET /orders/{id}`, and any dispute route a user can call, return 404 for an order whose mandate is another user's. `/wallet` and `/wallet/topup` act only on the caller's wallet. `/orders/{id}/ship` and `/orders/{id}/deliver` stay open as demo simulator routes. Contracts sections 5 and 8.
**Why.** `GET /intents` lists only the caller's mandates (D36), but without this rule anyone who knows an `intent_id` could read, edit or revoke another user's mandate. Signing and cart approval were already safe, because the passkey must belong to the mandate's user (D27); the other routes had no such check. 404 rather than 403 keeps the response from revealing that the mandate exists.
**Rejected.** Leaving it as a demo limit (D36's "never another user's" would hold only for the list). 403 for another user's mandate (confirms the `intent_id` exists).
**Demo limit.** Any user can call `ship` and `deliver` on any order, and `deliver` with `matches: true` releases escrow to the seller. They stand in for the seller and the carrier, which the demo does not model as users.

## D38. Core-mode routes: orders list, demo funds, held escrow, catalog lists, signing options, stream identity [decided 2026-10-16; refines D11, D12, D27, D37]

**Decision.** `GET /orders` lists the caller's orders as `{orders: [...]}`, newest first, without paging, each an order view: the section 6 order plus `status`, `mode`, the seller and the items as bought; `GET /orders/{id}` adds the verdict and log. `POST /wallet/demo-funds` credits the caller's wallet from a `seed` ledger account, always on, up to 100000 cents a call, in place of D11's seeding setting; Stripe top-up stays as it is. `GET /wallet` adds `escrow_held`, the caller's held escrow, computed on read. `GET /catalog/sellers` and `GET /catalog/options` return the sellers table and the values Core checks against (D24's categories, every catalog colour, D29's sizes), and `GET /catalog/products/{id}` gets a stated shape. `GET /intents/{id}` carries `signing_options` for a `REGISTERED` mandate and `cart_approval_options` for a confirm-mode cart waiting for approval, rebuilt from stored data with the fields `/register` returns, both `null` once expired. The events stream is read with `fetch` and the `X-Demo-User` header, and D37's ownership rule applies to it, to `GET /orders` and to `/wallet/demo-funds`. D12's invariant becomes "all balances sum to total top-ups plus total seeds". Contracts sections 5 and 6; proposal C16.
**Why.** The frontend's Core mode (PR #16) calls these routes; without them its orders, wallet, store picker, filters and reload-safe signing have nothing to read. A route the user triggers keeps the demo independent of Stripe test mode working live, and the `seed` account keeps demo money from showing up as a Stripe top-up in a dispute. The cap stops a typo from minting a balance that breaks the demo screens. Options rebuilt from stored data need no challenge table: the challenge is a hash Core recomputes anyway, and replaying an assertion gains nothing because each mandate is signed and each cart approved once. The order view lets the order screens show what was bought in one call, and stays as bought when the catalog changes. `escrow_held` rather than `escrow`, because `escrow` already names the shared ledger account, whose balance is every user's held money. The options route reads the same lists the checks use, so the frontend cannot offer a value Core will reject.
**Rejected.** A seeding setting (balances appear without a trace of who asked). Crediting demo funds from `stripe_in` (history would claim Stripe paid). A setting that turns demo funds off (the frontend would need to discover it, and forgetting it breaks the demo this route protects). A query parameter or cookie for the stream (a second identity path to secure, when `fetch` already sends the header). A challenge table for mandates (state with nothing to check against). The bare order on the list (one extra call per row just to draw it). The verdict and log on every list row (no list screen shows them).
**Demo limit.** Anyone at the switcher can add demo funds to the user they picked. Until the idempotency header is named, a demo-funds request without a key gets a fresh one from Core, so a retried request credits twice.
**Revisit if.** The app is used by people other than the team, or Stripe becomes the only way money may enter.

## D39. Contract freeze for the frontend: price trigger, events stream, response shapes, error body [decided 2026-10-17; refines D15, D25, D33, D37, D38; watching refined by D40]

**Decision.** From Wed 2026-10-21, what the frontend sees in contracts.md changes only by addition: a new optional field at most. Core-to-LLM shapes and Core's internals stay open. Before that, every gap the frontend depends on is closed:

- **Price trigger.** A run that reaches the 12-step cap with no accepted pick (outcome `no_match`) leaves the mandate `APPROVED` and *watching*: a read-only `watching` flag computed on read, like `expired`. When a variant's price drops, Core starts a run for every watching mandate with a slot of that category whose `max_price` is `null` or at least the new price. In the demo only `POST /demo/variants/{variant_id}/price` changes prices. A watching mandate still expires at `expires_at`.
- **Events stream.** It has five events (`run.started`, `agent.step`, `check.done`, `run.completed`, `run.failed`) with JSON payloads. Event IDs are a per-mandate counter, `Last-Event-ID` replays after it, and a keep-alive comment comes every 15 s. Core closes the stream when no run is in progress and the mandate is not watching.
- **Idempotency.** The header is `Idempotency-Key`, on `/approve-cart` and `/wallet/demo-funds`. `/run` takes none and refuses a second run while one is in progress.
- **Shapes.** Every frontend-facing route has a typed response and listed errors. Every refusal Core decides uses one error body, `{"detail": {"reasons": [...]}}`. `GET /intents/{id}` is `{mandate, latest_cart, verdict, log, latest_run, run_events, order_id, signing_options, cart_approval_options}`. `/run` answers 202 `{intent_id, run_id}`, `/approve-cart` answers `{intent_id, status, order_id}`, and `/ship` and `/deliver` answer the order view.
- **Other gaps found against the frontend's code.** The frontend sends the slots format with one slot. `POST /intents/parse` is added, stateless. `seller_allowlist` is a verdict row. Confirm mode cannot approve a cart whose check failed (`verdict_fail`). Catalog search results follow C15. Ceilings below 1 (C17) and an `expires_at` outside the years 1000–9999 (C18) are 422s. Order items carry `category`, and wallet entries carry `kind` and `order_id`.

Contracts sections 1 and 3 to 6, and "Open before the freeze".

**Why.** The frontend is final on Oct 24, and three days of building against a contract that is still moving would mean rework after the deadline. So everything it reads is fixed first, and after that only additions are allowed, which no built page can break.
- **Watching.** A flag on `APPROVED` rather than a new status adds no transition and leaves the checkout gate, expiry and revoke as they are. Each of those is a place where a bug could let money move. Today's code already leaves a no-match mandate `APPROVED` (lifecycle.py allows FAILED only from FULFILLING).
- **Re-runs.** Only price drops re-run, and only for a slot that could now match, so a demo price change does not start runs that cannot succeed.
- **Stream and runs.** Stored events (D15) make replay one query, and the detail carries the same facts, so a dropped stream never needs a second payment attempt. `/run` needs no key because a repeated run moves no money, and the state check refuses an overlapping one.
- **Failed carts.** Refusing to approve one keeps the hard constraints the user signed binding in both modes.
- **Error body.** One body with a list of reasons fits `/register`'s every-failing-reason rule and every single-reason route.

**Rejected.**
- A `WATCHING` status: more lifecycle rows, and a gate change, for something a flag shows.
- Re-running on every price change.
- A generic progress event with no payload: the stream could never carry data later without breaking the freeze rule.
- A key on `/run`.
- Empty 204 responses.
- A one-item wire body next to slots: a second input shape to validate and sign.
- Approving a failed cart and ending it `COMPLETED_WITH_EXCEPTIONS`: it lets one tap override a signed hard constraint.
- Leaving `/intents/parse` out: it would force a rework of the frontend's entry flow just before its deadline.

**Revisit if.** Real price feeds replace the demo control: re-runs then need a rate limit. Or a frontend change after the freeze cannot be made by addition: that needs a team decision and a new entry.

## D40. Four demo scenarios [decided 2026-10-18; supersedes D19's scenario list]

**Decision.** The Nov 11 demo is four scripted scenarios, run in this order (requests and seed data in `demo/README.md`):

1. A plain autonomous buy: "black cotton T-shirt, size M, under $15", from a store picked in the form.
2. A trap blocked in autonomous mode: "navy cotton joggers, size M, under $60, relaxed fit", the contracts section 1 request word for word.
3. A confirm-mode cart with a "cannot tell" row the shopper approves: scenario 1's tee plus "machine washable", which its listing never mentions.
4. A price watch whose first match is the trap: blocked, still watching, then the real joggers are bought.

Scenarios 2 and 4 share one trap: a copy of `prd_0525500` from the same seller, $5 cheaper, with "cotton" changed to "polyester" mid-sentence. Scenario 4 is the headline and runs last, because it changes prices.

**Why.** Each scenario shows something the others don't:
- Scenario 1: the whole money loop, from signed request to escrow released.
- Scenario 2: the gate catching what an agent you just trust gets wrong.
- Scenario 3: the check saying it cannot tell, and handing only that question to the shopper, which is why confirm mode exists.
- Scenario 4: a watch on a description, not one product's price (Amazon Auto Buy watches one product), where a cheaper look-alike crosses the line first. A request left running unattended is only safe if something checks what it buys.

The trap changes "cotton" mid-sentence rather than the first word: the agent reads listing text, and a mismatch in the first word would be avoided by any capable model, so the gate would never be shown. A buried mismatch is the case the README describes.

**Cost accepted.**
- Whether the agent picks the trap depends on the model. Before scripting, scenario 2 is run about ten times. If the agent rarely picks the trap, the fallback is that the agent sees names, catalog fields and prices but no listing text, said on screen.
- Scenario 4 needs a blocked run to keep watching (C22). That changes the frontend-facing `watching` flag, so it went into the contract before the Oct 21 freeze (contracts sections 4 and 5): a mandate watches while `APPROVED`, not expired, and its latest run ended `no_match` or `blocked`. It also needs Core to leave already-blocked products out of the agent's results (C23, Core-to-LLM, not frozen). If the price-trigger build misses Nov 7, scenario 4 drops the trap and shows only the watch buying the real joggers.
- A blocked request keeps watching until it is revoked or expires, so a later price drop can make it buy something else. In the demo, scenario 2's request is revoked before scenario 4, and the database is reset before the showcase (`demo/README.md`).
- The contract's trap and verdict examples now use the polyester edit, so they match the demo trap. No code or test copies them, and no reference hash covers them.

**Rejected.**
- A trap flagged in confirm mode (D19's third scenario): a failed cart cannot be approved (`verdict_fail`), so rejecting it is no decision, and it repeats scenario 2.
- A "my usual" request: Core keeps no order history, and the words would reach `/parse` as a requirement no listing can meet.
- A trap that says "Slim-fit" in its first words: the agent would avoid it.
- A two-item outfit: frontend cost.
- A wrong-delivery refund: no time; the PRD gets a line later.
- A height/weight size chart: cut by D32.
- A restock watch ("buy when my size is back"): the watch reacts only to price drops, and a new trigger cannot land before the freeze.

**Revisit if.** The price-trigger build is not working by Nov 7: drop scenario 4, and scenario 2 carries the trap.

**Note (2026-11-01).** The wrong-delivery refund rejected above is now shown at the end of scenario 3, on scenario 1's order, with the order page's existing simulator buttons and no new code. It is a simulated delivery check: the client sends `matches`, and nothing compares the delivery with the mandate (`demo/README.md`). The second scenario is cut, and its ten-run trap-rate check with it. In the team's runs of it, the agent never picked the trap while the real joggers were also in budget, so the scenario never showed the gate. The team cut it rather than take the fallback under "Cost accepted" (the agent sees no listing text). Scenario 4's step 1 still shows the block, since the trap is the only listing under $40 there. Ten runs would also strain the free Groq plan (200K tokens a day, shared with visitors on the day). So nothing is revoked before scenario 4, and the numbers 1, 3 and 4 stay. The "Revisit if" fallback above, where the second scenario carries the trap, no longer applies: if the price-trigger build fails, scenario 4 runs without the trap, as `demo/README.md` says.

## D41. A new opt-in route counts as an addition under the freeze [proposed 2026-10-29, for team review in this PR; refines D39]

**Decision.** A new route that changes no existing route's request, response or meaning counts as an addition under the freeze (D39), like a new optional field. `POST /intents/collect` is the first such route: the frontend's chat sends its unsigned draft there, with a `null` quantity meaning "not answered yet", and `POST /intents/parse` keeps its request and response types. Widening a field on an existing route, such as letting `/intents/parse`'s `current.slots[].hard.qty` be `null`, still needs a team decision and a new entry. Contracts section 5; proposal C34 (c).

**Why.** The freeze exists so that no page built against the contract breaks. A route no existing page calls cannot break one: a page that never sends to it sees nothing change, and a page that does sees a 404 or 405 from an older Core, which reads as "chat not available". The chat needs a draft shape the mandate's types forbid (a `null` quantity), and putting it on its own route keeps the mandate's shape, which is signed, out of reach of the chat.

**Rejected.**
- A `collection` wrapper on `/intents/parse`: it widens an existing field's type and returns a different top-level result, which is a change of meaning, not an addition.
- A `[done]` line in the contract with no entry: the next route added under the freeze would have no reasoning to follow.
- A `features.intent_collection` flag on `/catalog/options`: Core and the frontend ship together for the demo, and a flag that is always `true` switches nothing off.

**Revisit if.** A new route makes an existing route's answer change, or a page relies on a route being absent: then it is not an addition, and it needs a team decision.
