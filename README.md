# Relay · IT5007 Group 2

Shared development setup for a React frontend, a Core API and an independent LLM service.
The frontend provides a local shopping demo with catalogue, authorizations, agent evidence,
wallet and orders. Core and LLM provide service entry points and environment checks;
real signing, payments and model calls remain integration work. The teammate's Core
implementation is integrated separately with its Git history.

## Requirements and first run

Install Git, Docker with Compose v2 and Make. Docker Desktop must be running. Windows users
can use WSL2 with Docker Desktop integration. No host Python, Node or PostgreSQL is required.

```sh
make up
make check
make smoke
```

`make up` copies missing environment files, builds locked images and waits for service
readiness. It does not overwrite existing environment files. `make down` stops this Compose
project and preserves database/dependency volumes.

| Service | Local address | Baseline behavior |
|---|---|---|
| Frontend | http://localhost:5173 | Shopping demo with local mock data; `/api/*` proxy available for Core integration |
| Core | http://localhost:8000/docs | `/health` checks its PostgreSQL connection |
| LLM | http://localhost:8001/docs | `/health` reports `model: not_configured`; model routes return 501 |
| Database | `127.0.0.1:5434` | PostgreSQL 16 / pgvector; no business tables |

On a fresh database volume, `db/init/001-pgvector.sql` enables the vector extension. This
initialization runs only when the volume is first created. Keep existing database volumes;
if reusing an older volume, check the extension with `make smoke` and handle schema changes
through the Core owner's migrations.

## Structure and boundaries

```text
frontend/       React/Vite entry point and development proxy
core/           Core health scaffold and readiness tests
llm/            Independent service scaffold and boundary tests
db/init/        Fresh-database extension initialization
scripts/        Read-only live environment check
```

Only Core receives database configuration. LLM has no database-network access, Core token,
wallet credentials or repository-wide source mount. Frontend receives only its Vite proxy
target. Core is the intended caller of LLM; the model service does not perform purchases.
Private service networks and separate localhost/debug bridges keep the service boundaries
distinct. All published ports bind to `127.0.0.1`.

Compose uses project `relay-dev`, a pgvector database volume and port 5434, independent of
the original PostgreSQL 17 scaffold on port 5433. That earlier database is not deleted.

## Reproducible dependencies and configuration

- Node 24.4.1, Python 3.13.16 and uv 0.13.0 are pinned through version files and image digests.
- Commit `frontend/package-lock.json`, `core/uv.lock` and `llm/uv.lock` with their manifests.
- Source mounts support live reload. Container dependencies live in named volumes and are
  synchronized from the locks, using package caches prepared during image builds.
- Root `.env` configures Compose from `.env.example`. Core/LLM examples prepare optional
  native work; Compose sets its service environment explicitly. Real `.env` files are ignored.
- Change the named port variables in root `.env` if ports are occupied. Internal ports stay
  fixed. Future provider keys belong only in the LLM service configuration.

## Commands and checks

| Command | Purpose |
|---|---|
| `make setup` | Build images without starting services |
| `make up` / `make down` | Start / stop the complete environment |
| `make status` / `make logs` | Inspect services / follow logs |
| `make frontend` / `make core` / `make llm` | Start one service and its prerequisites |
| `make db-up` / `make db-down` | Start / stop the database |
| `make check` | Frontend lint/test runner/build, Core lint/tests and LLM lint/tests |
| `make smoke` | Verify live PostgreSQL/pgvector, Core, LLM and frontend proxy |
| `make local-frontend-setup` / `make local-frontend-check` | Optional host Node workflow |

Frontend tests cover identity, catalogue, briefs, signing hashes, agent checkout and
wallet/order lifecycle. Core tests check successful readiness,
connection failures and missing configuration; LLM tests check liveness and explicit 501
responses. GitHub Actions runs the same Make commands. Native frontend work uses the Node
version from `.nvmrc`.

Use `COMPOSE` to select an isolated project for parallel verification, for example
`make COMPOSE='docker compose -p relay-setup-review' up`, with different host port variables.
