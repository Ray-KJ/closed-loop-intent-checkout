# Frontend alignment and integration gaps

Reviewed against main `a3407db` and the remote Core branches on 2026-10-14.
The team has subsequently chosen **one product per purchase**. The frontend keeps
its total-budget control and existing quantity behavior; it does not add multi-item
editing or separate per-unit budgeting. The shared [contracts](../docs/contracts.md)
and `core/mandates` still contain 1–3 slots, so the Core owner must reconcile that
older design with this team decision before freezing the API.

## Current frontend

| Area | Behavior after this update | Remaining integration |
|---|---|---|
| Purchase scope | One product; existing total budget and quantity controls | Confirm the one-product wire schema with Core |
| Colors | Multiple exact colors or any color; sorted/deduplicated on new writes; one color match is enough | Use Core's catalogue vocabulary; search remains a single-color API |
| Dates | Date only, through the selected Singapore day; 1h–30d validation at edit and registration | Core normalizes UTC expiry and rechecks authoritative time |
| Expiry | API returns a read-only expired flag; UI uses it; GETs do not transition stored status | Core must implement the same read/transition rules |
| Identity | Predefined demo-user switcher, no password/signup; legacy local identities retained | Configure actual seeded Core IDs; X-Demo-User selects identity |
| Mandate list | List omits cart/verdict/log; selected detail fetched separately | Agree detail response extensions and envelopes |
| Passkeys | Demo flags in demo mode; real browser WebAuthn enrolment and assertions in Core mode | Core registration/sign routes and resume/cart request options are missing |
| Images | Product/variant image_url rendering with an explicit unavailable-photo fallback | Provide accessible real images and image_url fields |
| Agent progress | Demo searches each allowed color; Core mode uses fetch SSE with identity header | Core run/SSE endpoints, event names and reconnect policy remain pending |
| Wallet | Local demo funds in demo mode; Stripe Payment Element/test top-up path in Core mode | Core top-up, wallet and verified webhook routes; configure public test key |
| Delivery | Only exception verdicts lead to COMPLETED_WITH_EXCEPTIONS; simulator accepts any selected demo user | Core owns settlement and the simulator routes |

## Core branch inspection

| Remote branch | Code found | Frontend implication |
|---|---|---|
| core/skeleton | Health route, DB/lifecycle/hash/gate foundations | Not a purchase API |
| core/catalog-search | Skeleton plus GET /catalog/search, products/variants schema | Search response is `{products: [...]}`; detail, sellers and options routes are absent |
| core/payment | Catalog search plus transactional wallet/ledger/escrow functions | Payment functions are not yet exposed as HTTP routes |
| core/mandates | Payment plus create/register/check_pick functions using slots | No intent/passkey/run/SSE routes yet; scope needs the new one-product decision |

These branches were read, not merged. The current frontend branch still has the
shared health scaffold. All entries in the [API list](../docs/frontend-api-list.md)
remain pending requirements, regardless of code found on another branch.

## Modes and limits

Default `VITE_API_MODE=demo` preserves browser-local records under `relay.demo.v2`.
Core mode uses HTTP through `/api` and **never falls back to mock money, passkeys or
products** on failure. Seeded user IDs come from VITE_DEMO_USERS_JSON. Its local user
selection is separate from the demo store.

Default `VITE_CORE_INTENT_SCHEMA=single` sends the flat one-product hard/soft PATCH
proposal, with max_price retaining total-budget semantics. This needs Core agreement.
For testing the older slots wire contract, `slots` mode sends exactly one slot and
maps the existing total budget to max_total; it still has no multi-item UI. Server
spending-ceiling/quantity requirements can reject drafts the local demo permits.
No old signed local payload is rewritten into a new valid server signature.

Missing Core endpoints are shown as errors. REGISTERED resume after reload needs
`signing_options`; confirm-cart needs `cart_approval_options` in detail (proposals,
not agreed contract fields). Image imports, real model calls and end-to-end payment
verification remain integration work. See [API requirements](../docs/frontend-api-requirements.md).

## Other shared work

Contracts record a tested LLM-to-database route through host.docker.internal:5434
with Compose defaults. Demo deployment isolation must be fixed by the setup/Core
owners; no deployment config is changed here. Judge/trap models and evaluation
thresholds remain open; local mock tests do not establish model accuracy.

[WebAuthn reference](https://developer.mozilla.org/en-US/docs/Web/API/PublicKeyCredential)
and [Stripe confirmation reference](https://docs.stripe.com/js/payment_intents/confirm_payment)
were used for browser integration. See the [walkthrough](../demo/README.md) and
[product data including required images](../docs/product-data-requirements.md).
