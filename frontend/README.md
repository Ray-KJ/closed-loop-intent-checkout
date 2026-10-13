# Relay frontend

React, Vite and React Router with shared UI components and plain CSS.

Run `make frontend` from the repository root for Docker, or use Node from `.nvmrc`:

```sh
cd frontend
npm ci
npm run dev
```

The UI provides navigation, demo sign-in/sign-out, account settings and a simulated
signing passkey. Catalogue, purchase briefs, authorization, wallet and order screens
remain placeholders until their respective feature changes.

Demo access accepts any email and an 8-character password. Passwords are never stored
or verified against an account. This is a local identity switcher, not authentication.
The passkey flag is simulated; no WebAuthn credential is created.

Mock state is stored in `localStorage` under `relay.demo.v2`, with an in-memory fallback
when storage is unavailable. Existing version-2 records are retained. Shared fixtures
include three stores, clothing products and variants. Each new identity receives
SGD 200 in demo seed entries, once; wallet operations arrive with the wallet screen.
These API helpers do not call Core or the LLM service.

Run `make frontend-check` for lint, identity/storage tests and the production build.
