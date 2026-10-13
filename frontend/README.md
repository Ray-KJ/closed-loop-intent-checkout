# Relay frontend

React, Vite and React Router with shared UI components and plain CSS.

Run `make frontend` from the repository root for Docker, or use Node from `.nvmrc`:

```sh
cd frontend
npm ci
npm run dev
```

The UI provides navigation, demo sign-in/sign-out, account settings and a simulated
signing passkey. The catalogue supports keyword, category, color, size and price
filters, shows store names and passes a matching product/variant into the buying
workspace as a starting point. Purchase briefs, authorization, wallet and order
controls arrive in subsequent changes.

Demo access accepts any email and an 8-character password. Passwords are never stored
or verified against an account. This is a local identity switcher, not authentication.
The passkey flag is simulated; no WebAuthn credential is created.

Mock state is stored in `localStorage` under `relay.demo.v2`, with an in-memory fallback
when storage is unavailable. Existing version-2 records are retained. Shared fixtures
include three stores, clothing products and variants. Each new identity receives
SGD 200 in demo seed entries, once; wallet operations arrive with the wallet screen.
These API helpers do not call Core or the LLM service.

Run `make frontend-check` for lint, identity/storage and catalogue tests and the production build.

Catalogue prices use integer SGD cents. All variant filters must match the same
in-stock variant; results are sorted by product ID and limited to 20. The starting
point uses the first matching variant and carries its IDs in the `/agent` URL.
The buying workspace previews this selection; editing the brief arrives next.
