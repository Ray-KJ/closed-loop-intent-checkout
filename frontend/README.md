# Relay frontend

React, Vite and React Router with shared components and plain CSS.

Run `make frontend` from the repository root (Docker), or use Node from `.nvmrc`:

```sh
cd frontend
npm ci
npm run dev
```

Run `make frontend-check` for lint, tests and production build.
It runs them in demo mode; a hand-run `docker compose run frontend npm run test` gets the service's Core mode instead.

## Purchase flow

The team chose one product per purchase. The UI keeps one editable brief, quantity
and total budget. The per-item price input is hidden; explicit per-item limits from chat remain preserved; it does
not add multi-item slots. Both limits survive parsing, follow-ups and draft edits.
Choose product/variant → review requirements, allowed colors/stores and expiry date
→ confirm the brief → sign → start the agent → inspect evidence → checkout/escrow
→ shipment → matching release or mismatch refund.

Allowed colors are alternatives, not simultaneous requirements. Expiry is date only:
the entire selected Singapore date is included, then permission ends at the next
midnight. Edits and registration require 1 hour to 30 days remaining. Signing does
not extend expiry. Lists use the API's expired flag and fetch selected detail
separately; reads do not rewrite the mandate state.

## Local demo (default)

Choose an existing user at `/login`, without email/password signup. New predefined
local identities receive SGD 200 once. Older local identities, orders and ledger
entries remain accessible. Mock state uses `relay.demo.v2`, with an in-memory
fallback if storage is blocked. Switching away and back does not reseed a wallet.

Passkeys, parsing, judging, stock and ledger transfers are simulated. The fixture
agent searches each allowed color and picks one variant. Failed or unverifiable
checks block autonomous checkout. Confirm mode can approve an exception (displayed
as Cannot tell), but a failed cart cannot be approved. Order snapshots retain the
checked listing. Delivery with accepted exceptions completes WITH_EXCEPTIONS.
Requests with no match or an autonomous blocked cart watch for price drops until
expiry; the authorization page includes a demo price-change control.

GET list/detail are read-only. Attempting an expired transition can persist EXPIRED;
revoking an already-expired authorization succeeds with EXPIRED. Paid records do not
expire. Intent/order reads are scoped to the selected user; demo ship/deliver controls
can be operated by any selected user. Real server enforcement is still required.

## Five sample authorizations

Settings → Prepare five samples configures the normal local authorization list with
one revoked, one expired, one failed/refunded, one completed/released and one
signed request watching for a price drop. Existing terminal
examples are reused. Older duplicates are archived from the list, with their
records, orders and ledger retained. Active permissions must be finished or revoked
first. Preparation is once per user; repeating it does not duplicate records or funds.
New purchases can subsequently be added normally. These are mock-store records,
not a separate preview page or backend/LLM results. Demo funding is added only if a
missing sample purchase needs it. Expired authorizations have no Revoke button.

## Core integration mode

Copy `.env.example` to `frontend/.env.local` and configure:

```dotenv
VITE_API_MODE=core
VITE_CORE_API_BASE=/api
```

Restart Vite. Configure CORE_PROXY_TARGET and VITE_DEMO_USERS_JSON with the team's
API address and actual seeded users. Keep `http://localhost:5173` for WebAuthn.

Docker Compose starts the frontend in Core mode: `compose.yaml` sets
`VITE_API_MODE=core`, `VITE_CORE_API_BASE=/api` and CORE_PROXY_TARGET (its Core
container). Vite does not let `.env` files override a variable already set in the
container, so the mounted frontend/.env.local cannot switch Docker back to demo; set
`VITE_API_MODE=demo` in the root `.env` and run `make up` instead. The other VITE
settings, such as VITE_DEMO_USERS_JSON, still come from frontend/.env.local.

Core mode calls the real API with X-Demo-User and never falls back to mock data.
It uses browser WebAuthn registration/signing and fetch-based SSE. Stripe test
Payment Element needs VITE_STRIPE_PUBLISHABLE_KEY=pk_test_... and a Core-created
client_secret. Only the verified server webhook credits the wallet.

The wire format always uses exactly one slot. The UI total budget maps to
max_total, while the per-item cap maps to slot hard.max_price. Either can be null;
neither is derived from the other. Parsing receives
current slots and returns the complete replacement. Order pages display bought
item snapshots, and wallet pages use escrow_held and transaction kinds.

Core mode keeps Add demo funds, with an idempotency key reused on retry. It follows
latest_run and watching via SSE, resumes with Last-Event-ID after disconnects,
and never repeats a purchase POST merely because a stream disconnected. Failures
show structured refusal reasons rather than substituting demo data.

Core currently includes the catalog lists, wallet/order routes, run/events,
approval/revoke and the run worker, as well as passkeys, mandate routes and demo
price changes. LLM `/parse` is implemented; `/judge` and `/agent/step` remain pending.
Core requirement-collection integration remains pending. The price control requires an explicit catalogue variant selection
and never takes its default from the latest cart. See PRD_ALIGNMENT.md for
the route inventory and the API list for all required endpoints.

## Team handoff

- [API URL/input/output list](../docs/frontend-api-list.md): every entry remains a pending requirement.
- [Detailed API requirements](../docs/frontend-api-requirements.md).
- [Current alignment and branch findings](PRD_ALIGNMENT.md).
- [Required product data and images](../docs/product-data-requirements.md).
- [Local demo walkthrough](../demo/README.md).

ProductVisual renders product/variant image_url when available. Missing or broken
photos use a labeled fallback; synthetic fixtures still have no real photos.

## Requirement collection

Blank briefs have no assumed quantity or budget. Color/size choices distinguish
unanswered from explicitly any. Starting products suggest category/color/size; the
shopper confirms them and sets quantity and spending limits. Chat updates only the
active brief summary; rejected requests and the transcript stay in chat. Category
switches offer keep/reset, and review explains missing decisions. Partial briefs
and conversations can be saved locally; Core-mode drafts survive page reloads.

The color palette shows all API-provided colors as clickable swatches with named
removable chips. There is no color search/text input or unanswered-state button. Swatches are illustrative, not verified product RGB values. Any-size is
explicit; multiple-size lists are still outside the signed contract. Both price
limits are preserved independently; an explicit unit cap remains visible in the
purchase/signing summary even though its input is hidden.

The frontend calls the proposed Core collection wrapper described in
[the integration handoff](../docs/frontend-collection-integration.md). Core has not
yet implemented it. In Core mode chat explains that the service needs an update
and leaves the brief unchanged; manual form completion/review remains available.
There is no automatic switch to demo and no direct browser call to LLM. Demo mode
uses a limited deterministic simulator, clearly labeled; it is not a Groq test.

## Live chat preview before Core collection integration

An optional local adapter can connect the real UI to the real LLM without editing
Core's production routes. It reads authenticated current options from Core, then
calls LLM `/parse` in collect mode. It has no DB/provider credentials, no host port,
and no purchase routes. The browser still has no provider key or direct LLM URL.

```sh
docker compose -f compose.yaml -f compose.collection-preview.yaml up -d --build --wait collection-preview frontend
```

Open http://localhost:5173/agent and choose an existing demo user if needed. The
page must say **Live LLM test**. Start a new brief, then try:

1. `I want light colors, with a total budget of SGD 50.`
2. `One dress, size M.`
3. `It should be cotton and machine washable.`

The first message saves the light selection and budget, asking for category,
size and quantity. The next completes those decisions. Optional text conditions
remain editable; `/judge` is still pending. Current DB options have Black, Dark
Blue and White, so only White is proposed for light colors. No 42-color catalog
is fabricated. The full vocabulary becomes available after real catalog import.

This uses Groq quota; failures/rate limits are shown, never replaced by simulated
responses. Purchasing/signing and other Core mutations are disabled in this mode.
Saved preview briefs use separate local storage from normal Core/demo drafts.
It is a development testing aid, not completed production Core integration.

To restore normal Core mode and stop the adapter, without deleting any volumes:

```sh
docker compose up -d --force-recreate frontend
docker compose -f compose.yaml -f compose.collection-preview.yaml stop collection-preview
```

Offline adapter checks (no model calls):

```sh
docker compose run --rm --no-deps -v "$PWD/scripts:/preview" llm uv run --frozen pytest /preview/test_collection_preview.py
```

## Pending contract proposals

The [contract proposal log](../core/contract-proposals.md) now contains draft C34
(collection/catalog vocabulary and the public-interface freeze decision) and C35
(alternative sizes through an optional `hard.size_allowlist`). Formal contracts
were not edited. The brief form now previews clickable size alternatives. Multiple
sizes are stored as local `preview_sizes`, can continue through the opt-in chat
collection DTO and block formal review/creation. Chat sends `hard.size_allowlist`
only to collection, never to mandate endpoints. Choosing one size or explicitly Any
removes the list. Signing/matching support awaits coordinated implementation of C35.
Displaying the full palette and hiding price inputs are UI-only changes.
