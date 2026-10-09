# Closed-Loop Intent Checkout

Shopping agents buy the wrong thing. Ask for "navy cotton joggers, size M, under $60, relaxed fit", and an agent that gets four of those five right has still bought the wrong product. One benchmark of 100 purchase requests found about 29% wrong-product purchases when nothing checked the agent's choice ([Delta Network](https://blog.delta.network/); the vendor's own figure, not independently replicated). This project checks the agent's cart against what the shopper actually asked for before any money moves, and holds the payment in escrow until delivery matches. It does not make the agent better at shopping. It stops a wrong pick from becoming a wrong payment.

**Who it is for:** a shopper handing a single purchase to an agent, on a marketplace that runs the agent, the catalog and the wallet itself.

**Why not just a search bar, or trust the agent:** a search bar is enough when the top result fits. Requests with several constraints are where it fails, especially when the deciding detail is buried in the listing text ("slim fit", when the shopper asked for relaxed). Trusting the agent is the 29% problem above.

**Why the marketplace, not the payment network:** a network that sits between wallets and merchants it does not own can check *where* the money goes and *how much*, but not *what* is bought; a wrong product surfaces afterwards, as a dispute. A marketplace owns the catalog, so it can check the product itself before payment.

---

## See it first

[`demo/`](demo/README.md) walks through three scenarios with screenshots:

| # | Scenario | What it shows |
|---|---|---|
| 1 | Happy path | Request → signed mandate → agent buys → money held in escrow → released on delivery |
| 2 | Trap blocked (autonomous) | The shopper asked for "relaxed fit". The top search hit is a planted trap: a copy of a real listing with "Slim fit" written in, labelled as a trap in the seed data. The judge fails it, quoting that line; the agent cannot check out |
| 3 | Trap flagged (confirm) | The review screen shows the failing constraint; the shopper rejects the cart |

**The demo is staged, and says so.** The catalog is a real fashion dataset with generated prices, sizes and planted near-miss listings; the money is Stripe test mode. It is evidence that the mechanism works as designed, not evidence about real shoppers.

---

## The idea

> **The agent proposes; Core decides.** A model can be fooled. The code that moves money takes no instructions from it.

- **The agent cannot act.** It proposes searches and a final pick; Core runs them. The service that reads seller-written text has no database access and no credentials.
- **Nothing is paid before it is checked.** Every constraint gets a verdict with evidence, and the cart that gets paid must be byte-for-byte the cart that was checked.
- **A wrong purchase can still be undone.** Money sits in escrow until delivery matches the request.

Terms the rest of this file assumes:
- **Mandate:** the shopper's request turned into structured constraints and signed with their device passkey.
- **Hard constraint:** one with a catalog field to check against (size, colour, category, price, quantity, seller). **Soft constraint:** one without (material, care, fit), so a model judges it from the listing text.
- **Verdict:** pass, fail or exception (cannot tell; the shopper decides) for each constraint, with its evidence.
- **Checkout hash:** a fingerprint of the checked cart. Payment is refused for any cart that does not match it.
- **Modes:** *autonomous* (the check is a gate: a fail blocks checkout) and *confirm* (the shopper sees the verdicts and approves the cart with the passkey).

---

## How it works

```mermaid
flowchart TB
  FE["React app + passkey"]
  STRIPE["Stripe (external)"]
  PROV["LLM provider (external)"]
  subgraph CORE["Core API (one app, one database)"]
    API["API layer: validation, demo login, progress stream, Stripe webhook"]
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
  LLM["LLM service: parse, agent step, judge. No database, no credentials"]
  FE --> API
  FE -->|card details go straight to Stripe| STRIPE
  API -->|"create PaymentIntent (secret key)"| STRIPE
  STRIPE -->|webhook| API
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
  L-->>C: hard + soft constraints
  U->>C: confirm + sign with passkey
  loop at most 8 steps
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

## Run it

```bash
cp .env.example .env              # target: add keys; .env is never committed

# database, one-time: Postgres + pgvector in Docker (the only containerised part)
docker run -d --name checkout-db -p 5432:5432 -e POSTGRES_PASSWORD=dev pgvector/pgvector:pg16
docker exec checkout-db createdb -U postgres checkout

python data/scripts/fetch_hm.py   # downloads the dataset locally (not committed)

# Core, one-time: local config (dev-only password, not a secret), dependencies, schema
cd core && cp .env.example .env && uv sync && uv run alembic upgrade head

# each in its own terminal
uv run uvicorn core.app:app --reload --port 8000   # from core/
uvicorn llm.main:app --reload --port 8001
cd frontend && npm install && npm run dev
```

The dataset script, the LLM service and the frontend aren't built yet; the database and Core lines work today.

Why only the database runs in Docker: [`docs/decisions.md`](docs/decisions.md) D21.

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
- **Move real money.** Top-ups use Stripe test mode; escrow is our own ledger.
- **Check products outside its own catalog.** That is the point of a closed loop. No agent identity checks, no multi-party payment network.
- **Promise the judge cannot be fooled.** Seller text can mislead a model. Hard constraints are checked in code, escrow refunds a wrong delivery, and listings with injected instructions are part of the evaluation.

---

## Evaluation

TODO after the demo. Three questions, each with its decision rule fixed in advance in the [PRD](docs/prd.md): does the check cut wrong purchases without blocking too many right ones; how often does the judge agree with human labels, for each kind of soft constraint; does an itemised review screen catch planted mismatches better than a one-line summary. Model-judged results are reported as a spread over repeated runs, never as a single run.

---

## Repository layout

```
├── frontend/       React app
├── core/           FastAPI: intent, rules, catalog, ledger, Stripe
├── llm/            FastAPI: parse, agent step, judge
├── eval/           trap set, eval runner, results
├── demo/           scenario scripts, screenshots, video link
├── data/scripts/   dataset download + import
└── docs/           PRD, contracts, decision log
```

## Data

Product catalog built from the H&M Personalized Fashion Recommendations dataset (Kaggle), used for non-commercial academic purposes under the competition's rules. The dataset is **not** redistributed in this repo; `data/scripts/` downloads it locally. Prices, sizes, stock, sellers and planted near-miss listings are generated on top.

## Team

| Area | Owner |
|---|---|
| Frontend, review screens, demo flows | TODO |
| LLM service, trap generation, eval | TODO |
| Core API, ledger, Stripe, contracts | TODO |

## Status

In development. The design is agreed and recorded in `docs/`; the services are being built. Demo at the NUS School of Computing Term Project Showcase on 11 November; evaluation results follow before the final submission.
