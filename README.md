# Closed-Loop Intent Checkout

IT5007 course project, group 2.

A shopper hands a purchase to an AI agent on a marketplace with a built-in wallet. Before any money moves, the platform checks the agent's cart against what the shopper actually asked for, and holds payment in escrow until delivery matches.

**Why a closed loop.** A payment network that sits between wallets and merchants it does not own can check *where* the money goes and *how much*, but not *what* is bought; a wrong product surfaces afterwards, as a dispute. A marketplace owns the catalog, so it can check the product itself against the signed request before payment.

> Status: in development. Sections marked TODO are filled as the build lands.

## Demo scenarios

| # | Scenario | What it shows |
|---|---|---|
| 1 | Happy path | Request → signed mandate → agent buys → money held in escrow → released on delivery |
| 2 | Trap blocked (autonomous) | The top search hit says "dry clean only"; the judge fails it, quoting the listing; the agent cannot check out |
| 3 | Trap flagged (confirm) | The review screen shows the failing constraint; the shopper rejects the cart |

TODO: one command per scenario, plus screenshots.

## Architecture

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

**The agent proposes; Core decides.** Calls go one way, Core to the LLM service. The LLM service reads untrusted seller text, so it holds no database access and no credentials: it can only return proposals and verdicts. Core runs the agent's loop, executes only the two allowed proposal kinds (`search`, `pick`), and is the only part that can check out or move money. A fooled model can produce a bad suggestion, never a bad payment. Why: [`docs/decisions.md`](docs/decisions.md) D5–D7.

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

Data shapes, lifecycle and endpoints: [`docs/contracts.md`](docs/contracts.md).

## Run it

TODO once the skeleton exists. Target:

```bash
cp .env.example .env              # add keys; .env is never committed

# database: Postgres + pgvector in Docker (the only containerised part)
docker run -d --name checkout-db -p 5432:5432 -e POSTGRES_PASSWORD=dev pgvector/pgvector:pg16

python data/scripts/fetch_hm.py   # downloads the dataset locally (not committed)

# each in its own terminal
uvicorn core.main:app --reload --port 8000
uvicorn llm.main:app --reload --port 8001
cd frontend && npm install && npm run dev
```

Why only the database runs in Docker: [`docs/decisions.md`](docs/decisions.md) D21.

## Repo layout

```
├── frontend/       React app
├── core/           FastAPI: intent, rules, catalog, ledger, Stripe
├── llm/            FastAPI: parse, agent, judge
├── eval/           trap set, eval runner, results
├── data/scripts/   dataset download + import
└── docs/           PRD, contracts, decision log
```

## Evaluation

TODO after the demo. The questions: does the intent check cut wrong purchases without blocking too many right ones, how often does the judge agree with human labels for each kind of soft constraint, and does an itemised review screen catch planted mismatches better than a one-line summary.

## Data

Product catalog built from the H&M Personalized Fashion Recommendations dataset (Kaggle), used for non-commercial academic purposes under the competition's rules. The dataset is **not** redistributed in this repo; `data/scripts/` downloads it locally. Prices, sizes, stock, sellers and planted near-miss listings are generated on top.

## Team

| Area | Owner |
|---|---|
| Frontend, review screens, demo flows | TODO |
| LLM service, trap generation, eval | TODO |
| Core API, ledger, Stripe, deploy, contracts | TODO |
