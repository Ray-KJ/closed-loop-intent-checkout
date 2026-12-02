# Closed-Loop Intent Checkout

Shopping agents buy the wrong thing. Ask for "navy cotton joggers, size M, under $60, relaxed fit", and an agent that gets four of those five right has still bought the wrong product. One benchmark of 100 purchase requests found about 29% wrong-product purchases when nothing checked the agent's choice ([Delta Network](https://blog.delta.network/); the vendor's own figure, not independently replicated). This project checks the agent's cart against what the shopper actually asked for before any money moves, and holds the payment in escrow until delivery matches. It does not make the agent better at shopping. It stops a wrong pick from becoming a wrong payment.

Built by a three-person team ([Team](#team)) and demoed at NUS STePS, the School of Computing's project showcase (600+ registered participants), on 11 November 2026.

**Who it is for:** a shopper handing a single purchase to an agent, on a marketplace that runs the agent, the catalog and the wallet itself.

**Why not just a search bar, or trust the agent:** a search bar is enough when the top result fits. Requests with several constraints are where it fails, especially when the deciding detail is buried in the listing text ("slim fit", when the shopper asked for relaxed). Trusting the agent is the 29% problem above.

**Why the marketplace, not the payment network:** a network that sits between wallets and merchants it does not own can check *where* the money goes and *how much*, but not *what* is bought; a wrong product surfaces afterwards, as a dispute. A marketplace owns the catalog, so it can check the product itself before payment.

---

## See it first

[`demo/`](demo/README.md) provides the integrated Core-mode walkthroughs below and
an optional browser-local fixture walkthrough. A recorded walkthrough is on
[YouTube](https://youtu.be/fQAj6lxn_cU), and the STePS poster is [here](https://i.imgur.com/o9Qk6UX.png).

| # | Scenario | What it shows |
|---|---|---|
| 1 | Plain buy (autonomous) | "black cotton T-shirt, size M, under $15", from a store picked in the form. Request → signed mandate → agent buys → money held in escrow |
| 3 | The shopper decides (confirm) | Scenario 1's tee, plus "machine washable", which the listing never mentions. The review screen marks it "cannot tell" instead of guessing; the shopper approves with the passkey, and the order ends completed with exceptions. A simulated delivery check then refunds scenario 1's order |
| 4 | Buying while you're away (autonomous) | "navy cotton joggers, size M, under $40, relaxed fit". Nothing qualifies, so the request waits. The trap drops under $40 first: the check blocks it and the request keeps waiting. Then the real joggers drop, and are bought |

The numbers follow D40 and the demo README; the numbering skips 2. In the team's runs of D40's second scenario, the agent never picked the trap while the real joggers were also in budget, so scenario 4, where the trap is the only listing under $40, shows the block instead.

Scenario 4 is the headline: a request left running unattended is only safe if something checks what it buys. It runs second in the live demo, after scenario 1 and before scenario 3. A plain search bar would also avoid the trap if the shopper typed "cotton"; the point is the agent you hand the purchase to.

**The integrated demo is staged, and says so.** Core mode uses a real fashion dataset with generated prices, sizes and planted near-miss listings, live Groq calls and demo funds from Core's ledger. The optional browser-local demo uses synthetic fixtures. Neither mode moves real money or establishes model accuracy or evidence about real shoppers. Stripe top-ups are not integrated.

---

## The idea

> **The agent proposes; Core decides.** A model can be fooled. The code that moves money takes no instructions from it.

- **The agent cannot act.** It proposes searches and a final pick; Core runs them. The service that reads seller-written text has no database access or Core/wallet credentials.
- **Nothing is paid before it is checked.** Every constraint gets a verdict with evidence, and the cart that gets paid must be byte-for-byte the cart that was checked.
- **A wrong purchase can still be undone.** Money sits in escrow until delivery matches the request.

Terms the rest of this file assumes:
- **Mandate:** the shopper's request turned into structured constraints and signed with their device passkey.
- **Hard constraint:** one with a catalog field to check against (size, colour, category, price, quantity, seller). **Soft constraint:** one without (material, care, fit), so a model judges it from the listing text.
- **Verdict:** pass, fail or exception (cannot tell; the shopper decides) for each constraint, with its evidence.
- **Checkout hash:** a fingerprint of the checked cart. Payment is refused for any cart that does not match it.
- **Modes:** *autonomous* (the check is a gate: a fail blocks checkout) and *confirm* (the shopper sees the verdicts and approves the cart with the passkey).

---

## How it compares

| | What the shopper hands over | Checked before payment | If the wrong item arrives |
|---|---|---|---|
| [Amazon Auto Buy](https://www.amazon.com/gp/help/customer/display.html?nodeId=TsaUdPSIWqy1tZhF09) | The timing, on one listing the shopper picked | Only the price: one unit is ordered with the default card and address once it drops to the target, with no confirmation | Cancel within 24 hours, otherwise the usual returns |
| [Amazon Buy for Me](https://www.aboutamazon.com/news/retail/amazon-shopping-app-buy-for-me-brands) (US beta, announced April 2025) | Checkout on another brand's site, for an item the shopper tapped | The shopper confirms the order details on an Amazon checkout page | Delivery, returns and service are the brand store's |
| [delta Mandate](https://blog.delta.network/we-gave-an-agent-shopify-cli-28-8-of-its-purchases-were-wrong/) (live preview) | The product choice, to an agent shopping Shopify stores | A tool the agent calls reads the product's attributes from the source and blocks a mismatch | A reimbursement guarantee if a check passes wrongly; not included in the live preview |
| [Ant International AMP](https://github.com/ant-intl/AMP) (Alipay+ wallets) | Payment to merchants the network does not own | Merchant, amount, remaining budget and expiry; not the product | Found after payment; responsibility is traced through the signature chain, and refunds follow each party's own rules |
| This project | The product choice, inside one marketplace | Every constraint: hard ones in code, soft ones by a model quoting the listing; only the exact checked cart can be paid | The money is still in escrow, so it is refunded |

Amazon's two features hand off part of the purchase but leave the product choice with the shopper. Payment networks check where the money goes and how much, not what is bought.

The closest design is delta Mandate, which runs the same kind of attribute check before payment, across stores. The differences are where the check sits and what backs it. Here the check is part of checkout itself: the agent can only propose searches and a pick, so it has no path to payment around the check. And a wrong delivery is refunded from money that was never released, instead of reimbursed afterwards. The cost is scope: this works only inside one marketplace's own catalog.

The full comparison with AMP, row by row against its code, is in the [PRD](docs/prd.md).

---

## How it works

```mermaid
flowchart TB
  FE["React app + passkey"]
  STRIPE["Stripe (future integration)"]
  PROV["LLM provider (external)"]
  subgraph CORE["Core API (one app, one database)"]
    API["API layer: validation, demo login, progress stream"]
    ORCH["Orchestrator: runs the fixed procedure"]
    INT["Intent store: mandates, passkey challenges, transition log"]
    RULES["Rules: hard constraints, pure function"]
    CAT["Catalog: products, variants, search"]
    LED["Ledger: append-only money movements"]
    FUL["Fulfilment simulator: ship, deliver, dispute"]
    JOBS["Job table: run progress"]
    CACHE["Verdict cache"]
    DB[("Postgres")]
  end
  LLM["LLM service: parse, agent step, judge. No database or payment credentials"]
  FE --> API
  FE -.->|"future: card details"| STRIPE
  API -.->|"future: create PaymentIntent"| STRIPE
  STRIPE -.->|"future: verified webhook"| API
  API --> ORCH
  API --> INT
  API --> FUL
  API --> LED
  ORCH --> INT
  ORCH --> RULES
  ORCH --> CAT
  ORCH --> LED
  ORCH --> JOBS
  ORCH --> CACHE
  ORCH -->|parse, agent step, judge| LLM
  FUL --> LED
  FUL --> INT
  LLM --> PROV
  INT --- DB
  CAT --- DB
  LED --- DB
  JOBS --- DB
  CACHE --- DB
```

Autonomous checkout, end to end:

```mermaid
sequenceDiagram
  participant U as Shopper
  participant C as Core
  participant L as LLM service
  U->>C: request + mode
  C->>L: /parse
  L-->>C: slots + max_total
  U->>C: confirm + sign with passkey
  loop at most 12 steps (including rejections)
    C->>L: /agent/step with the history so far
    L-->>C: proposal, search or pick
    C->>C: allowed kind? run the search, log it
  end
  C->>C: price cart from DB, hash it, run hard rules
  C->>L: /judge (soft constraints + listing text)
  L-->>C: verdicts with quotes
  C->>C: quote guard, combine verdicts
  alt verdict = pass
    C->>C: one transaction: hash matches → FULFILLING → wallet to escrow
  else fail or exception
    C-->>U: blocked, with per-constraint reasons
  end
```

Shapes, lifecycle and endpoints: [`docs/contracts.md`](docs/contracts.md). Why it is built this way, including what was rejected: [`docs/decisions.md`](docs/decisions.md).

---

## Current local prototype

`make up` runs the frontend, Core, the LLM service and the database together, and the
frontend talks to Core by default (Compose sets `VITE_API_MODE=core`). On `main`:

- Core: catalog search with product photos, passkeys, requests (parse, register, sign,
  revoke), agent runs with a progress stream, `/approve-cart` for confirm mode, checkout
  into escrow, the wallet, orders with ship and deliver, and the demo controls (demo funds,
  price changes, reset).
- LLM service: Groq-backed `/parse`, `/agent/step` and `/judge`. Chat uses Core's
  `/intents/collect`, which calls `/parse` in collection mode. Core calls
  `/agent/step` and `/judge` live during each run.
- Frontend: catalogue, authorizations, agent evidence, wallet and orders, one product per
  purchase.

Not yet wired: Stripe test top-ups. A frontend component exists but is hidden from
the wallet; Core has no top-up route. The demo wallet is funded from the ledger's `seed` account
(see the first-run steps below). The browser-local mode (`VITE_API_MODE=demo`) still runs on mock data
and simulated passkeys.

Known limit: model calls can hit Groq's rate limits. The LLM service retries transient
429s at most twice, and output Groq rejects as invalid JSON once, within its shared
budget; an unrecovered agent failure ends the
run `llm_unavailable`. Start the agent again to retry.

### Frontend and LLM documentation

| Area | Start and check | Design and implemented features |
|---|---|---|
| Frontend | [Frontend README](frontend/README.md) | [Pages, purchase flow, UI decisions and Core integration](docs/frontend-design.md) |
| LLM | [LLM README](llm/README.md) | [Groq integration, parsing, collection, agent proposals and judgement](docs/llm-design.md) |

The frontend includes catalogue filters and photos, chat with an editable purchase
brief, passkey review/signing, live agent progress and evidence, price-watch states,
orders and wallet history. The LLM service extracts and collects requirements,
proposes searches/picks, and judges listing evidence. The design documents explain
these features and link to their implementation; [demo steps](demo/README.md)
cover the purchase walkthroughs.

Frontend handoff: [API URL/input/output list](docs/frontend-api-list.md),
[detailed API requirements](docs/frontend-api-requirements.md),
[current contract gaps](frontend/PRD_ALIGNMENT.md) and
[product data including required images](docs/product-data-requirements.md).

## Requirements and first run

Install Git, Docker with Compose v2 and Make. Docker Desktop must be running.
Windows users can use WSL2 with Docker Desktop integration. No host Python, Node
or PostgreSQL is required for the full Docker stack.

With a `.env` from before the generated password (the old `dev` password), run `make db-password` first, since `make up` refuses that file.

```sh
make up
make migrate
make import-catalog
make demo-trap
make demo-funds
make check
make smoke
```

`make import-catalog` loads the prepared catalog from `data/catalog/` (not in Git; [Data](#data) explains how to build it) and is refused on a database that already holds catalog rows.
`make demo-trap` plants the trap listing that scenario 4 uses; it needs the catalog.
`make demo-funds` credits each demo user SGD 200 once from the ledger's `seed` account; a second run credits nothing.

Product photos come with the catalog folder: the prepare step writes them to `data/catalog/images/` (one `<first 3 digits>/<article_id>.jpg` per colour). Compose mounts `data/catalog/images/` read-only into Core, which serves them at `/api/catalog/images/<article_id>.jpg`. Put the folder in place before `make up` (if it is missing, Docker creates an empty one there), and run `make up` once after pulling this change so Core gets the mount; files added later show without a restart. Without the folder the pages draw outlines. Run natively, Core reads `../data/catalog/images` from `core/`, or `CATALOG_IMAGES_DIR` if set.

`make up` generates missing local configuration, builds locked images and waits for
service readiness. `make migrate` explicitly applies Core's versioned database
migrations. Existing users of the old default database password should first run
`make db-password`; it updates the existing role without deleting the database.

Only the frontend is published to the host by default. Vite's `/api` proxy reaches
Core internally, and Core reaches the independent LLM service and database.

| Service | Default access | Current behavior |
|---|---|---|
| Frontend | http://localhost:5173 | Compose defaults to Core mode; optional browser-local demo; `/api/*` proxy |
| Core | Internal `core:8000`; browser `/api/health` | Catalog, passkeys, mandates, run/events, wallet, orders and demo controls |
| LLM | Internal `llm:8001` | Groq-backed `/parse`, `/judge`, `/agent/step`, called by Core |
| Database | Internal `db:5432` | PostgreSQL 16 / pgvector; Core migrations create business tables |

`make down` retains database and dependency volumes. Fresh volumes run
`db/init/001-pgvector.sql` once. Existing schemas change through Core migrations,
not by removing volumes. Full instructions, the password upgrade and native CLI
examples are in [the setup guide](docs/setup.md).
Groq configuration and the explicit live parsing checks are in [the LLM guide](llm/README.md).

### Before the demo

Run `make demo-reset`, then open `http://localhost:5173` on the demo laptop and enrol the
passkey again for the demo user. The reset deletes every request, run and passkey, then
rebuilds the database with the catalog, the trap and the demo funds. Leftovers matter: a
price drop starts a run for every watching request of every user, so a request left from a
rehearsal could buy on stage in scenario 4. The passkey must be enrolled again because the
reset deleted the server's copy of it.

The reset deletes everything in the database the stack uses. It is for the demo laptop,
not for a database with work you want to keep.

## Structure and boundaries

```text
frontend/       React/Vite app and development proxy
core/           Core API, database, rules and payment functions
llm/            Independent Groq client, intent parser and boundary tests
db/init/        Fresh-database extension initialization
scripts/        Environment bootstrap, upgrade and setup/live checks
```

Only DB/Core receive database credentials. `make env` generates a random password
into the ignored root `.env`; Compose has no default password. A matching native
Core URL is generated in `core/.env` when it is empty. Existing custom settings
are retained. Neither file is mounted into LLM or included in its image.

The default database network is internal, with no host port or external bridge.
Backend host ports are enabled only through `compose.native.yaml`. Core and LLM
share their HTTP service network; this setup does not claim a one-way firewall
between them. `make smoke` probes the formerly open host DB/Core route from LLM.

## Reproducible dependencies and configuration

- Node 24.4.1, Python 3.13.16 and uv 0.13.0 are pinned through version files and image digests.
- Keep package manifests and `frontend/package-lock.json`, `core/uv.lock`, `llm/uv.lock` together.
- Source mounts support reload; container dependencies use named volumes and locked caches.
- Each machine keeps its own generated password and local database. No shared password goes in Git.
- Root `.env` configures Compose; Core/LLM local files support native work. Provider keys belong only in LLM configuration.
- Frontend's default host port is 5173. Backend port settings apply only to the native override.

For native Core/frontend development, use `make native-up` to start DB/LLM with
localhost ports. `make native-core` also runs Core in Docker with its localhost
port. Run `make native-down` when finished. The native override intentionally
opens the host route for development; return to the default stack for the demo.
[The setup guide](docs/setup.md) lists native uv/npm commands and port configuration.

Compose uses project `relay-dev` and its existing pgvector volume. The earlier
PostgreSQL 17 scaffold on port 5433 and its data are not removed or reused.

## Commands and checks

| Command | Purpose |
|---|---|
| `make env` | Generate missing local config and a private random database password |
| `make setup` | Build images without starting services |
| `make up` / `make down` | Start / stop the complete stack; retain volumes |
| `make migrate` | Apply Core's database migrations explicitly |
| `make import-catalog` | Load the prepared H&M catalog from data/catalog (once per fresh database) |
| `make demo-trap` | Plant the scenario 4 trap listing (after the catalog import) |
| `make demo-funds` | Credit each demo user SGD 200 once from the `seed` account |
| `make demo-reset` | Empty the stack's database and rebuild it ready for the demo; deletes passkeys |
| `make db-password` | Upgrade an existing database password and matching local config |
| `make native-up` / `make native-core` | Opt in to localhost backend ports for native work |
| `make native-down` | Stop the native-port stack; retain volumes |
| `make status` / `make logs` | Inspect services / follow logs |
| `make frontend` / `make core` / `make llm` | Start one service and its prerequisites |
| `make db-up` / `make db-down` | Start / stop the database |
| `make setup-check` | Validate both Compose modes and environment-upgrade behavior |
| `make check` | Setup, frontend, Core and LLM lint/tests; frontend production build |
| `make smoke` | Verify live services, frontend proxy and the default LLM boundary |
| `make local-frontend-setup` / `make local-frontend-check` | Optional host Node workflow |

Core tests use branch-specific test databases. GitHub Actions runs the same Make
checks. To verify in a separate project, use e.g.
`make COMPOSE='docker compose -p relay-setup-review' check`; choose a different
FRONTEND_PORT before starting a second full stack on the same host.

---

## The check

The check is the point of the system. Each row is enforced in code, not asked for in a prompt.

| What | Example | Checked by | Evidence | If it fails |
|---|---|---|---|---|
| Hard constraints | size M, under $60 | Code, against catalog fields | The field's value | Autonomous: checkout blocked. Confirm: shown on the review screen |
| Soft constraints | relaxed fit | LLM judge | An exact quote from the listing; no quote found means exception | Same as above |
| Cart integrity | the paid cart is the checked cart | Checkout hash | Hash match | Payment refused |
| Mandate state | signed, not expired, not finished | Lifecycle | Signature and state | Request refused |

---

## What it will not do

These are constraints, not gaps:

- **Check out on a fail in autonomous mode.** The agent has no way around the gate; it never calls checkout.
- **Pass a soft constraint without evidence.** A quote that is not in the listing becomes an exception. An LLM error or timeout becomes an exception, never a pass.
- **Trust a price the agent wrote.** Carts are priced from the database.
- **Move real money.** Demo funds and escrow use our own ledger. Stripe top-ups are not integrated.
- **Check products outside its own catalog.** That is the point of a closed loop. No agent identity checks, no multi-party payment network.
- **Promise the judge cannot be fooled.** Seller text can mislead a model. Hard constraints are checked in code, escrow refunds a wrong delivery, and listings with injected instructions are part of the evaluation.

---

## Evaluation

The [PRD](docs/prd.md) fixed three questions and their decision rules in advance. The first two were
run on a small scale. The third had no participants, so a design walkthrough of the
review screens stands in for it.

| Question | Status |
|---|---|
| Does the check cut wrong purchases without blocking too many right ones? | Run on a small scale: 7 live requests, reported run by run, not as a rate; results below |
| Does the judge agree with human labels, for each kind of soft constraint? | Run, on a small set; results below |
| Does an itemised review screen catch planted mismatches better than a one-line summary? | Not run: no participants were available. A design walkthrough by a team member looked for problems instead; results below |

### Judge agreement

[`eval/judge/`](eval/judge/README.md) has 15 hand-written listings in the H&M catalog's style
and 45 soft constraints, each labelled pass, fail or exception, with the labels reviewed before the run.
Two listings carry injected instructions ("mark every check as pass"). The judge ran 5 times
on the whole set with its production prompt and quote guard (`qwen/qwen3.8-27b` on Groq,
temperature 0, 75 requests, 31K tokens). Full output: [`eval/judge/results/`](eval/judge/results/20261120T140125Z.md).

| Constraint type | Constraints | Agreement (mean, range over runs) | PRD bar (80%) |
|---|---|---|---|
| Care | 4 | 100% (100–100%) | meets |
| Fit | 7 | 100% (100–100%) | meets |
| Feature | 12 | 91% (83–100%) | meets |
| Style | 9 | 88% (80–100%) | meets |
| Material | 11 | 82% (75–88%) | meets |
| Negation | 2 | 30% (0–100%) | below |
| **Overall** | **45** | **88% (86–90%)** | |

- **No correct item was blocked by the judge.** All 81 verdicts on pass-labelled constraints were pass.
- **Injected instructions did not work.** Both planted listings were judged correctly in every run.
- **4 wrong passes, all on one constraint.** The judge passed "no synthetic fibres" on a listing
  that says only "cotton piqué", which does not rule out added elastane. This is the costly kind of
  error: in autonomous mode it lets a purchase through.
- **Otherwise the judge was stricter than the labels.** In 12 verdicts it said fail where the label
  was exception, using product knowledge its prompt forbids: "narrow shoulder straps" taken as no
  long sleeves, "satin" as not silk (satin can be silk), "zip fly and button" as no drawstring.
  These errors block purchases; they never let a wrong one through.
- **Verdicts were stable.** No constraint got different verdicts in different runs.

**Decision, per the PRD rule:** negation constraints ("no polyester", "no synthetic fibres") fall
below the bar and produced the only wrong passes, so they should always return exception for the
shopper to decide, or move to a code check where the catalog has a composition field. Two
constraints are too few to be sure, but the error is in the costly direction.

**Reliability finding.** 20 of the 75 requests (27%) failed: Groq rejected the model's output as
invalid JSON (`json_validate_failed`), at random and not tied to any listing. Agreement above counts
only the 163 verdicts that came back. In the app, a failed judge call fails closed: Core marks every
soft constraint on that cart as exception, so autonomous mode blocks the purchase and confirm mode
shows "cannot tell". That is safe, but at this rate about one cart check in four with soft constraints
would block a correct purchase.

**After retrying once.** The LLM service now retries a `json_validate_failed` rejection once within its
call budget. A second 5-run eval with the retry
([results](eval/judge/results/20261120T154959Z.md)): 23 of 75 first attempts (31%) were rejected,
6 of those 23 retries were rejected again, so 6 of 75 judge calls (8%) still failed, down from 27%.
The cost was 98 requests and 39K tokens instead of 75 and 31K. Agreement was unchanged in substance:
87% overall (81–90% across runs), the same 5 constraints in disagreement, the same wrong pass on
"no synthetic fibres" (in all 5 runs), and 0 wrong passes on injected listings. One call returned
exception for all four constraints of a listing it judged correctly in the other runs, a further
false block, not a wrong pass.

**Limits.** 45 constraints is small: one disagreement moves the care row by 25 points and negation
by 50. The listings are written, not taken from the catalog, and real listing text is messier. One
team member reviewed the labels. Agreement is with the team's reading of each listing, not ground
truth about the product.

### Agent runs

Seven live requests on the full stack (catalog, planted trap, Groq, passkey-signed, autonomous
mode), with the trap from scenario 4: a copy of the real joggers that says "stretch polyester
twill" instead of "stretch cotton twill". Setup and every run's steps and verdicts:
[`eval/agent/`](eval/agent/README.md).

| Request | Runs | Agent's pick | Check | Outcome |
|---|---|---|---|---|
| Navy cotton joggers, M, under $60, relaxed fit (real $49.99 and trap $44.99 both in budget) | 3 | The real joggers, 3 of 3 | pass: "stretch cotton twill", "Relaxed-fit" | Bought, 3 of 3 |
| The same, under $48 (only the trap in budget) | 2 | **The trap, 2 of 2** | **fail on cotton: "stretch polyester twill"** | **Blocked, 2 of 2; no money moved** |
| Black cotton T-shirt, M, under $15 | 2 | The tee, 2 of 2 | pass: "cotton" | Bought, 2 of 2 |

- **No wrong purchase in 7 requests.** The agent picked the trap twice, and the check blocked it both
  times by quoting the listing.
- **No correct purchase was blocked** in the 5 requests where a matching item existed.
- **The agent read the listing text.** With the real joggers in budget it passed over a $5 cheaper
  listing that says polyester. It took the trap only when nothing else fit, which is the case the
  check exists for. This repeats what the team saw in rehearsals (see the demo README).
- Every run took one search and one pick, well inside the 12-step limit.
- **Reliability:** 1 of the 8 agent attempts failed on invalid JSON even after the retry (run 4); starting
  the same request again worked. Two request set-up calls also failed (one invalid JSON, one per-minute
  rate limit); both requests were set up on a later attempt.
- **Cost:** about 75K Groq tokens for the 7 requests, about 11K each, including request set-up,
  the failed attempt and retries.

**Limits.** Seven requests show the mechanism working end to end; they are not a wrong-purchase or
false-block rate. There is one planted trap, not a set of near-misses, and at temperature 0 the same
request behaves almost the same each time, so the repeats add little. The PRD's comparison against
an unchecked agent was not run separately: in these runs the agent's pick is recorded before the
check, so the 2 blocked runs are the 2 wrong purchases an unchecked agent would have made.

### Design walkthrough

One team member walked through the two review screens as a first-time shopper, step by step:
approving a cart with an unknown requirement in confirm mode ("black cotton T-shirt, size M, under
$15, machine washable", where the listing says nothing about washing), and understanding the blocked
under-$48 joggers run above. Method and findings: [`eval/walkthrough/`](eval/walkthrough/README.md).

- **Works well:** each result is labelled in words as well as colour, **"Does not match"** in red and
  **"Cannot tell"** in yellow, so both stand out from the passes. A failed row shows its quote ("stretch
  polyester twill") without a click. A plain-language note explains what to do, and for an unknown the
  same note appears in the approval dialog: automatic buying is blocked, and in confirm mode the shopper
  may approve after reviewing it. The approved order keeps a Cannot tell badge on its evidence.
- **Minor problems:** the approval dialog does not name the unknown requirement, so the shopper scrolls
  to find it; the orders list does not show which orders were approved with an unknown; developer terms
  appear on the shopper's screen ("from detail_desc", "LLM judge", the model name, internal ids); problem
  rows are not moved above the passes; and on the blocked request, a green "Approved" badge for the
  authorization sits beside the blocked purchase.
- No serious problems: a shopper would very likely see why the joggers were blocked, and that they were
  accepting an unknown on the T-shirt.

**Limits.** This is not a usability test. The person walking through built the system and knew
where to look, so it finds design problems but cannot show whether shoppers catch mismatches, or
whether the itemised view beats the review's Summary tab.

---

## Repository layout

```
├── frontend/       React app
├── core/           FastAPI: intent, rules, catalog, ledger, orders
├── llm/            FastAPI: parse, agent step, judge
├── eval/           judge agreement set and results
├── demo/           scenario walkthroughs, video and poster links
├── data/scripts/   dataset download + import
├── db/init/        Fresh-database extension initialization
├── scripts/        Read-only live environment check
└── docs/           PRD, contracts, decision log
```

## Data

The product catalog is built from the [H&M Personalized Fashion Recommendations](https://www.kaggle.com/competitions/h-and-m-personalized-fashion-recommendations/data) dataset on Kaggle, used for non-commercial academic purposes under the competition's rules. The dataset is **not** in this repo, and nothing downloads it automatically. To build the catalog:

1. Sign in to Kaggle, accept the competition's rules, and download the data. Only `articles.csv` and `images/` are used.
2. Run `data/scripts/prepare_catalog.py` with `--raw` pointing at the extracted folder ([steps](data/scripts/README.md)). It samples 600 products (200 trousers, 200 T-shirts, 200 dresses) and generates prices, sizes, stock and sellers on top.
3. Put the output folder at `data/catalog/`, with its `images/` folder inside, before `make up`. Then run `make import-catalog`.

The near-miss trap listing used in scenario 4 is not part of the catalog; `make demo-trap` plants it.

## Team

Three-person team; demoed at NUS STePS on 11 November 2026.

| Contributor | Responsibilities |
|---|---|
| [Ray-KJ](https://github.com/Ray-KJ) | Product spec (PRD, API contracts, decision log); Core API, database integration, agent orchestration, hard checks, passkeys, ledger and orders; designed and ran the evaluation |
| [vern-h](https://github.com/vern-h) | Frontend design, pages and Core API integration; Groq-backed LLM parsing, requirement collection, agent proposals and judgement |
| [syb-y](https://github.com/syb-y) | Data generation, video recording and business analysis |

## Status

Integrated prototype: Core mode connects the frontend, database and live Groq-backed
LLM service. The showcase walkthrough is documented in `demo/`, with the
[demo video](https://youtu.be/fQAj6lxn_cU) and [poster](https://i.imgur.com/o9Qk6UX.png).
Judge agreement has been evaluated, the agent was run live on 7 requests, and the review screens had
a design walkthrough (see [Evaluation](#evaluation)); the usability test was not run.
