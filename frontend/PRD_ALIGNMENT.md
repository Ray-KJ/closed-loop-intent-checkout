# Frontend alignment and integration gaps

Documentation refreshed on 2026-11-12 against main `7ba2e31`.
[Contracts](../docs/contracts.md) define the shared protocol. The UI handles **one
product per purchase** using exactly one wire slot. Its existing quantity and total
budget controls remain. Core mode also preserves and edits the independent per-unit
cap: total budget maps to `max_total`, and the unit cap maps to slot `hard.max_price`.
Neither limit is inferred from the other; `null` stays `null` through parsing and edits.
There is no flat-schema switch or multi-product editor.

## Frontend behavior

| Area | Current behavior | Integration dependency |
|---|---|---|
| Brief | Collect sends current draft and flat confirmation metadata to `/intents/collect`; consumes the bare complete result | Core supplies catalog options and calls LLM collect mode |
| Size | One selected size or explicit Any; old multi-size drafts keep other choices and request size re-selection | C35 is deferred; no size_allowlist in Core requests/results |
| Colors and dates | Alternative exact colors; date-only expiry through the selected Singapore day, with 1h–30d validation | Core validates catalog values and authoritative time |
| Identity | Seeded demo switcher configured with VITE_DEMO_USERS_JSON; X-Demo-User on Core requests | IDs must match seeded Core users |
| Passkeys | Browser enrollment/assertions; reload obtains signing/cart options from fresh detail; enrollment race rereads registered credentials | Real passkey/browser integration needs a running Core and migrated DB |
| Evidence | Slot prefixes normalized for display; fail cannot be approved; exception displays Cannot tell; null quotes render as no quote without implying a listing defect | Core remains the payment gate |
| Progress | Uses latest_run state/outcome/reason; follows watching requests across completed runs; reconnects with Last-Event-ID and rereads detail | Run worker and SSE routes |
| Price demo | Searchable catalogue selector starts empty; product, variant, seller and current price identify the explicit target, independently of the latest cart | Demo price route plus run worker |
| Orders | Displays purchased item snapshots and seller from the order, without reconstructing history from today's catalog | Order list/detail and simulator routes |
| Wallet | Uses escrow_held and entry kind/order_id; Add demo funds stays available in Core mode with a stable retry key | Wallet/demo-funds routes; Stripe is not integrated and its control is hidden |
| Errors | Structured reasons, invalid values and FastAPI validation are readable; failed requests retain their details | Shared refusal format |
| Images | Product/variant image_url with a labeled missing/broken-image fallback | Dataset image import |

## Backend availability at this revision

Main includes health, catalog search/detail/sellers/options, passkey begin/finish/list,
intent create/parse/collect/patch/register/sign/list/detail, run/events, cart approval/revoke,
wallet/demo-funds, order list/detail/ship/deliver, and the demo price-change route.
Core also includes the run orchestrator and price-watch execution. The LLM model
endpoints parse, judge and agent step are implemented, and Core's production HTTP
agent adapter is wired in. Collection uses the real Core route. Complete purchase
verification requires the live stack; offline tests alone do not establish it.

The frontend adapter follows the documented target API; missing routes remain visible
errors. A successful frontend build or mock test does not establish end-to-end Core,
LLM, WebAuthn, Stripe or price-trigger integration. The [API list](../docs/frontend-api-list.md)
keeps **all entries pending** as a requirements handoff, regardless of backend progress.

## Local demo and remaining work

Docker Compose defaults to Core mode; frontend checks explicitly use demo mode.
Demo preserves existing `relay.demo.v2` identities, signed
records, orders and balances. New runs model watching/price-drop behavior, reject
failed carts even in confirm mode, and permit manual acceptance of exceptions.
Legacy signed payloads are not rewritten. Local fixtures and deterministic verdicts
are demonstrations, not model evaluations or the planned integrated dataset.

Database credentials and exposed ports are handled by the [setup workflow](../docs/setup.md).
The LLM service, catalog import and demo trap are implemented. Broader evaluation
and the standalone scenario scripts/media remain separate work. See the [walkthrough](../demo/README.md)
and [detailed API requirements](../docs/frontend-api-requirements.md).
