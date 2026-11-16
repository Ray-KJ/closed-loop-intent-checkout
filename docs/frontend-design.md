# Frontend design

Owner: Huang Kuan-Hsin. For startup and checks, see the
[frontend README](../frontend/README.md). This document explains the current React
implementation. [Contracts](contracts.md) define the shared API and lifecycle.

## Purpose and design reference

Relay helps a shopper delegate a clothing purchase while keeping budget, seller
permissions and evidence visible. Chat makes the request easy to express; the
editable brief lets the shopper check exactly what will be authorized.

[Claude design reference](https://claude.ai/artifact/CQs2nA8smrzVCvFiBywaqs) is the
external design artifact supplied for the project. The implemented pages and
components below describe the repository; the reference link is not a substitute
for screenshots or a recording of the running app.

## Pages and navigation

| Route | Purpose | Main implementation |
|---|---|---|
| `/catalogue` | Search/filter clothes, inspect photos/variants/sellers and choose a starting product | `CataloguePage.jsx` |
| `/agent` | Chat and edit one purchase brief; select permissions, expiry and mode | `AgentPage.jsx` |
| `/approve/:authorizationId` | Review/confirm the brief and sign with a passkey | `ApprovalPage.jsx` |
| `/authorizations` | Inspect authorization state, agent progress, evidence and price-watch controls | `AuthorizationsPage.jsx` |
| `/orders`, `/orders/:orderId` | List orders; inspect purchased snapshots and evidence; simulate fulfilment | `OrdersPage.jsx`, `OrderDetailPage.jsx` |
| `/wallet` | Available funds, held escrow, demo funding and transaction/order history | `WalletPage.jsx` |
| `/login`, `/settings` | Select a seeded identity, enrol a passkey and access mode-specific demo controls | `LoginPage.jsx`, `SettingsPage.jsx` |

Pages live in `frontend/src/pages/`. React Router handles navigation; `/` redirects
to the catalogue and unknown routes have a Not Found page.

```mermaid
flowchart LR
  Start[Catalogue or chat] --> Brief[Editable purchase brief]
  Brief --> Review[Review and confirm]
  Review --> Sign[Passkey signature]
  Sign --> Run[Start agent and inspect evidence]
  Run --> Order[Order held in escrow]
  Run --> Watch[No match or blocked: keep watching]
  Watch --> Run
  Order --> Delivery[Simulated delivery: release or refund]
```

The flow summarizes the autonomous path. Confirm mode adds a separate cart/evidence
review and passkey approval before payment. A failed cart cannot be approved;
Cannot tell rows can be accepted explicitly in confirm mode.

## Visual and interaction decisions

- **Chat beside an editable brief:** the transcript explains changes, while the
  purchase summary contains only the current request. Rejected purchases stay
  in chat rather than becoming part of the signed request.
- **Shared visual language:** `frontend/src/index.css` defines Manrope/system
  typography, blue primary actions, neutral cards and shared borders/spacing.
  Shared buttons, status badges, icons and form components keep pages consistent.
  Responsive grids collapse for narrow screens.
- **Visible choices:** catalog colors appear as named swatches with removable
  chips, not a long text search. Swatches are illustrative; catalog names and
  product photos are the reference. Size is one choice or explicit Any.
- **Evidence before payment:** each requirement has a labeled pass, fail or
  Cannot tell result. Available quotes name their source; a null quote is shown
  as no quote, never accessed as a string or treated as a passing result.
- **Readable progress:** search results can be expanded, rejections show field/
  item/store context, and explicit cent amounts in rationales display as SGD.
  Formatting does not modify stored events, budgets or LLM prompts.
- **Accessible interaction:** labeled controls, keyboard focus styles, a skip
  link and pressed/disabled states support keyboard use. Enter sends chat;
  Shift+Enter inserts a newline. This is not a claim of formal accessibility certification.

## Brief, authorization and evidence

The frontend edits exactly one product slot, with an explicit quantity. New
briefs assume neither quantity nor budget. Confirmed Any color/size differs from
an unanswered field. Starting-product values are suggestions; users confirm the
choices and set their spending limits.

Total budget maps to wire `max_total`; a separate per-unit cap maps to
`slots[0].hard.max_price`. Neither is calculated into a replacement for the other.
The per-unit input is hidden but explicit chat-entered caps remain in the summary
and signature review. Multiple sizes remain deferred: "S or M" requires one size,
and old local multi-size drafts preserve other choices while requesting size again.

Chat calls Core `/intents/collect`, which supplies catalog vocabulary to the LLM.
The result replaces the draft and carries confirmed/missing fields. The UI also
checks readiness; ready means the shopper may review, not that a purchase has
been signed or paid. Category switches offer keep/reset; independent soft
conditions remain individually editable.

Explicit positive store clauses are resolved in `lib/storeGuidance.js` against
loaded seller names/IDs. They update the unsigned Allowed stores controls only
after successful collection. Ambiguous or excluded store clauses do not invent
permissions; users can always choose stores in the form. LLM does not set seller IDs.

Expiry is date-only in Singapore time: the selected date is included, and expiry
is the next midnight. Draft edits/registration require 1 hour to 30 days remaining;
signing does not extend it. Expired authorizations hide Revoke. Approval is blocked
during an active run; an earlier cart is labeled when it remains available after
a later no-match run. Core rechecks eligibility and prices before payment.

Authorizations show run steps and per-condition evidence; orders show the purchased
snapshot and verdict without rebuilding history from today's catalog. Price-control
options identify the variant, price and Demo copy, and require an explicit selection
rather than defaulting to the latest (possibly blocked) cart. Wallet entries show
readable labels/amounts/order links without internal transfer references.

## Integration and component boundaries

```text
React pages/components → frontend API adapter → /api proxy → Core → LLM/Groq
                                                             → database/ledger
```

| Code under `frontend/src/` | Role |
|---|---|
| `App.jsx`, `state/`, `hooks/useResource.js` | Routes, selected identity and resource loading |
| `api/core.js`, `api/http.js`, `api/progress.js`, `api/views.js` | Core DTOs, errors, requests, fetch-based SSE and view mapping |
| `api/mock.js`, `api/store.js`, `mocks/` | Explicit browser-local simulated mode |
| `lib/brief.js`, `lib/authorization.js`, `lib/webauthn.js` | Brief readiness, expiry rules and browser passkey helpers |
| `ColorAllowlist`, `SizeSelector`, `StoreAllowlist`, `BudgetFields` | Shared requirement controls |
| `AgentProgress`, `CartReview`, `VerdictRows`, `OrderEvidence` | Agent traces, review and per-condition evidence |
| `ProductVisual`, `DemoPriceControl`, `ui`, `Icon` | Photos/fallbacks, demo prices and shared presentation |

Core mode uses `X-Demo-User`, browser WebAuthn and fetch-based SSE. Reconnection
uses `Last-Event-ID` and re-reads detail; it does not repeat a purchase POST.
Drafts/conversations are stored locally per identity and survive reloads. API
errors retain their actual meaning; the UI never silently changes to mock mode.
Only Core enforces ownership, signed permissions, checkout and ledger changes.
The demo identity selector itself does not authenticate a production user.

## Modes, tests and limits

Compose defaults to **Core mode**; a native Vite run with no mode configured
uses **browser-local demo**. Core mode loads imported catalog photos and live LLM
results. Demo mode simulates parsing, judging, passkeys and funds in
`relay.demo.v2`, with an in-memory fallback if storage is blocked. Core-mode
errors are not replaced with local fixtures. ProductVisual uses a labeled fallback
when a photo is missing or cannot load.

Only browser-local demo has Settings → Prepare five samples. It reuses terminal
examples and adds revoked, expired, failed/refunded, completed/released and watching
records without duplicating funds on repeated preparation. Active permissions must
be finished or revoked first; older duplicate examples are archived rather than
removing their order/ledger history. These samples are not backend or LLM results.

Stripe top-ups are not integrated and the existing component is not rendered by
the wallet. Add demo funds uses Core's seed ledger in Core mode. Ship/deliver and
price controls are labeled demo tools; delivery matching is simulated with a client
boolean, not a real delivery inspection. Neither mode moves real money.

`make frontend-check` runs lint, Vitest tests and a production build in demo mode.
The suite includes Core adapter, DTO/error, readiness, budget, saved-draft, evidence,
progress and simulated lifecycle cases. It does not establish a real browser/device
passkey test, live model accuracy, measured usability or end-to-end purchase success.
The catalog search currently returns at most 20 products and has no pagination.

## Optional isolated live chat preview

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
remain editable; this chat preview does not run `/judge` or checkout.
Suggestions use the options currently returned by Core. A three-color test
catalog may suggest only White for light colors; an imported catalog can offer
more shades. The adapter does not invent catalog options.

This uses Groq quota; failures/rate limits are shown, never replaced by simulated
responses. Purchasing/signing and other Core mutations are disabled in this mode.
Saved preview briefs use separate local storage from normal Core/demo drafts.
It is a development testing aid; normal Core mode uses the real collect route.

To restore normal Core mode and stop the adapter, without deleting any volumes:

```sh
docker compose up -d --force-recreate frontend
docker compose -f compose.yaml -f compose.collection-preview.yaml stop collection-preview
```

Offline adapter checks (no model calls):

```sh
docker compose run --rm --no-deps -v "$PWD/scripts:/preview" llm uv run --frozen pytest /preview/test_collection_preview.py
```

## Related documentation

- [Collection DTOs and store handling](frontend-collection-integration.md).
- [LLM design](llm-design.md) and [shared contract](contracts.md).
- [API requirements inventory](frontend-api-list.md) (deliberately marked pending, not a backend status report).
- [Alignment notes](../frontend/PRD_ALIGNMENT.md) and [demo walkthrough](../demo/README.md).
