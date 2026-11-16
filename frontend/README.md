# Relay frontend

React, Vite and React Router, with shared components and plain CSS. The frontend
lets a shopper describe clothes, review and sign a purchase authorization, follow
the agent, and inspect the resulting order and wallet entries.

## Start

For the integrated app, follow the repository's [first-run steps](../README.md#requirements-and-first-run)
for configuration, migrations, catalog and demo funds. With that setup complete:

```sh
make up
```

Open http://localhost:5173. **Docker Compose defaults to Core mode**: the UI calls
Core, which calls the live LLM service. Set a Groq key in `llm/.env` for chat and
agent runs; see the [LLM README](../llm/README.md). Select a seeded user at `/login`
and enrol a passkey in Settings before signing. The account switcher is a demo
identity selector, not a production login system.

For host development, use Node from `.nvmrc`:

```sh
cd frontend
npm ci
npm run dev
```

A bare native Vite start defaults to browser-local demo mode. To use Core natively,
copy `.env.example` to `frontend/.env.local`, set `VITE_API_MODE=core` and
`VITE_CORE_API_BASE=/api`, configure `CORE_PROXY_TARGET` to a reachable Core, then
restart Vite. See the [native setup guide](../docs/setup.md) for backend ports.
Keep the localhost origin for local WebAuthn registration and signing.

## Implemented features

| Area | What the shopper can do |
|---|---|
| Catalogue | Search and filter clothes; see photos, variants and sellers; use a product as a starting point |
| Purchase brief | Chat and edit the same structured requirements; save a partial brief locally |
| Authorization | Choose quantity, budget, colors, one size or Any, stores, expiry and buying mode; review and sign with a passkey |
| Agent progress | Follow search/pick steps, expand search results and read rejection reasons |
| Evidence | Read each requirement's pass, fail or Cannot tell result and available listing quote |
| Price watch | See waiting/blocked runs and use a clearly marked demo price control |
| Orders | Inspect purchase snapshots and evidence; simulate shipment, delivery and refunds |
| Wallet | See available/held funds, readable transaction history and order links; add demo funds |

The UI supports **one product per purchase**, with an explicit quantity. Colors
are alternatives; size is one size or explicit Any. A new brief assumes neither
quantity nor budget. Chat-entered per-unit caps and the total budget are preserved
separately, even though the per-unit input is hidden. Multiple sizes remain deferred.

The normal flow is: catalogue or chat → editable brief → review/confirm → passkey
signature → start agent → evidence → order/escrow → simulated delivery.
Signing authorizes the agent; a ready chat reply does not itself sign or pay.

## Core mode and browser-local demo

| Mode | Data and behavior |
|---|---|
| Core (Compose default) | Core database/catalog, live Groq calls, real browser passkeys and Core ledger demo funds |
| Demo (native Vite default) | Browser-local synthetic products, simulated parsing/judging/passkeys and wallet; no Core or Groq calls |

To use browser-local demo in Docker, set `VITE_API_MODE=demo` in the **root** `.env`
and run `make up`. Return it to `core` and run `make up` to restore integration.
`frontend/.env.local` cannot override a mode already set by Compose.

Core requests send `X-Demo-User`. The frontend calls `/intents/collect` for chat;
Core supplies catalog options and calls LLM collect mode. Agent HTTP integration
is implemented. Progress uses fetch-based SSE and resumes with `Last-Event-ID`.
API failures are shown without switching to mock data. Provider keys stay out of
the browser. Stripe top-ups are **not integrated** and are hidden from the wallet;
Core's demo funds and escrow use its ledger, with no real payments.

In browser-local demo, Settings → **Prepare five samples** adds/reuses revoked,
expired, failed/refunded, completed/released and price-watch examples. Mock state
uses `relay.demo.v2`; switching users does not reset it. Core mode uses database
records and does not automatically create these local samples.

## Check

From the repository root:

```sh
make frontend-check
```

This runs lint, offline tests and a production build in demo mode. Tests cover
Core request serialization and errors, brief choices, signing helpers, progress,
evidence and simulated lifecycle behavior. They do not make Groq calls or prove
browser passkey/device behavior or end-to-end model accuracy.

## Design and integration details

- [Frontend design](../docs/frontend-design.md): pages, visual decisions, shared components and optional live chat preview.
- [Collection integration](../docs/frontend-collection-integration.md): chat DTOs, store choices, readiness and creation.
- [Shared contract](../docs/contracts.md): authoritative API and lifecycle rules.
- [API URL/input/output list](../docs/frontend-api-list.md): requirements inventory, not an implementation tracker; entries deliberately remain pending.
- [Alignment notes](PRD_ALIGNMENT.md) and [detailed API requirements](../docs/frontend-api-requirements.md).
- [Demo walkthrough](../demo/README.md) and [required product data/images](../docs/product-data-requirements.md).
