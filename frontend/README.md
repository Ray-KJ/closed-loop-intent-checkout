# Relay frontend

React, Vite and React Router with shared components and plain CSS.

Run `make frontend` from the repository root (Docker), or use Node from `.nvmrc`:

```sh
cd frontend
npm ci
npm run dev
```

Run `make frontend-check` for lint, tests and production build.

## Purchase flow

The team chose one product per purchase. The UI keeps one editable brief, quantity
and total budget; it does not add multi-item slots or a separate unit-price control.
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
checks block autonomous checkout; confirm mode can explicitly approve a flagged
cart. Order snapshots retain the checked listing. Delivery with exceptions completes
WITH_EXCEPTIONS; a fail-only approved cart does not use that exception status.

GET list/detail are read-only. Attempting an expired transition can persist EXPIRED;
revoking an already-expired authorization succeeds with EXPIRED. Paid records do not
expire. Intent/order reads are scoped to the selected user; demo ship/deliver controls
can be operated by any selected user. Real server enforcement is still required.

## Core integration mode

Copy `.env.example` to `frontend/.env.local` and configure:

```dotenv
VITE_API_MODE=core
VITE_CORE_API_BASE=/api
VITE_CORE_INTENT_SCHEMA=single
```

Restart Vite. Configure CORE_PROXY_TARGET and VITE_DEMO_USERS_JSON with the team's
API address and actual seeded users. Keep `http://localhost:5173` for WebAuthn.
For Docker, mounted frontend/.env.local supplies the VITE settings; the Compose
CORE_PROXY_TARGET still points to its Core container.

Core mode calls the real API with X-Demo-User and never falls back to mock data.
It uses browser WebAuthn registration/signing and fetch-based SSE. Stripe test
Payment Element needs VITE_STRIPE_PUBLISHABLE_KEY=pk_test_... and a Core-created
client_secret. Only the verified server webhook credits the wallet.

The default single PATCH wire schema is a proposal matching the team's new decision.
`VITE_CORE_INTENT_SCHEMA=slots` can target the earlier contract using exactly one
slot, without changing the single-product UI or total-budget semantics. Confirm the
wire schema before enabling Core mode. Some response extensions also need agreement.

Inspected branches core/skeleton, core/catalog-search, core/payment and core/mandates
currently expose only health/search, not a complete shopping API. Enabling Core mode
now will show missing-route errors for the remaining features. The frontend's real
passkey/payment paths cannot yet be verified against those branches.

## Team handoff

- [API URL/input/output list](../docs/frontend-api-list.md): every entry remains a pending requirement.
- [Detailed API requirements](../docs/frontend-api-requirements.md).
- [Current alignment and branch findings](PRD_ALIGNMENT.md).
- [Required product data and images](../docs/product-data-requirements.md).
- [Local demo walkthrough](../demo/README.md).

ProductVisual renders product/variant image_url when available. Missing or broken
photos use a labeled fallback; synthetic fixtures still have no real photos.
