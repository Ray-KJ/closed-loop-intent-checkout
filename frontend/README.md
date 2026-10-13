# Relay frontend

React, Vite and React Router with shared UI components and plain CSS.

Run `make frontend` from the repository root for Docker, or use Node from `.nvmrc`:

```sh
cd frontend
npm ci
npm run dev
```

The initial UI provides the application shell, navigation, responsive styles, common
controls, route placeholders and a not-found page. Catalogue, account access, purchase
briefs, authorization, wallet and order features are added in subsequent changes.

Run `make frontend-check` to check lint, the test runner and the production build.
The current shell has no automated feature tests; those accompany later feature work.
