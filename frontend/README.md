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
workspace as a starting point. The buying workspace parses demo requests, lets you
edit hard/soft requirements, quantity, total budget, allowed stores, expiry and
buying mode, and saves the brief locally. Authorization review supports editing
DRAFT requirements, confirming the brief, simulated passkey signing, an
authorization list and revocation before payment. Agent execution, wallet and
order controls arrive in subsequent changes.

Demo access accepts any email and an 8-character password. Passwords are never stored
or verified against an account. This is a local identity switcher, not authentication.
The passkey flag is simulated; no WebAuthn credential is created.

Mock state is stored in `localStorage` under `relay.demo.v2`, with an in-memory fallback
when storage is unavailable. Existing version-2 records are retained. Shared fixtures
include three stores, clothing products and variants. Each new identity receives
SGD 200 in demo seed entries, once; wallet operations arrive with the wallet screen.
These API helpers do not call Core or the LLM service.

Run `make frontend-check` for lint, identity/storage, catalogue, purchase-brief and mandate tests and the production build.

Catalogue prices use integer SGD cents. All variant filters must match the same
in-stock variant; results are sorted by product ID and limited to 20. The starting
point uses the first matching variant and carries its IDs in the `/agent` URL.
The buying workspace uses this selection to prefill editable requirements.

The parser uses fixed English patterns, not an LLM. Unrecognized wording and
negations are retained as unresolved soft requirements for review. Saving a brief
also saves the conversation; drafts are scoped to the current identity and starting
variant. Saving alone does not sign an authorization, place an order or move funds.
Choose Review authorization to create a DRAFT mandate, edit it if needed, confirm
it to REGISTERED, then sign with the simulated passkey to APPROVED.

The expiry picker accepts a date only, interpreted in Singapore time (UTC+8)
regardless of device timezone. Permission includes the entire selected date and
expires at midnight at the start of the following day, stored as a UTC timestamp
with second precision. The initial date is tomorrow; today is also valid until it
ends. Allowed stores are `null`
for any store or a non-empty list of known seller IDs. These controls require the
corresponding Core contract changes during integration.

Confirming the brief freezes its requirements, store permissions and expiry.
Signing checks that the confirmed payload has not changed. The mock hashes the
contract's signed fields using RFC 8785 JCS (`canonicalize`) and SHA-256, with
safe-integer and Unicode validation. Signatures are simulated, not WebAuthn.
No Core API calls, agent actions or payments occur in this review/signing flow.

Expired DRAFT/REGISTERED/APPROVED records become EXPIRED when mock state is read;
the UI updates on reload/navigation. Revocation of an expired permission succeeds
with EXPIRED. Revoking an active permission before payment makes it REVOKED;
terminal states cannot be signed or edited. Existing orders and ledger entries
are preserved. Post-payment revocation is deferred with the escrow flow.
