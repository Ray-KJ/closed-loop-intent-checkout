# Shared setup and native development

The team uses the same locked images and dependency files. Each machine generates
its own database password; passwords and local data are not shared through Git.
Core owns database access; provider keys belong only to the LLM configuration.

## Default: all services in Docker

Install Git, Docker Desktop/Engine with Compose v2, and Make. Use a POSIX shell
(Windows: WSL2). Docker must be running. Host Python and Node are optional.

```sh
make up
make migrate
make import-catalog
make check
make smoke
```

`make import-catalog` loads SY's catalog from `data/catalog/` (not in Git; the folder comes from SY's prepare step) and is refused on a database that already holds catalog rows.

Open http://localhost:5173. Only the frontend has a host port. Vite forwards `/api`
to Core inside Docker; Core calls LLM at `http://llm:8001` and Postgres at `db:5432`.
The Docker frontend runs in Core mode by default; `VITE_API_MODE=demo` in the root
`.env` switches it to the mock store (frontend README, "Core integration mode").
`make migrate` applies the Core owner's versioned migrations to the development DB;
it is explicit, so ordinary starts do not change an existing database schema.
LLM `/parse` uses Groq; `/judge` and `/agent/step` remain scaffolds, so the full
shopping flow is not yet implemented.
The LLM container alone reads `llm/.env` for Groq configuration. See the
[LLM guide](../llm/README.md) for `make llm-provider-check`, an explicit live
connection test, and `make llm-parse-check` for two live parsing cases. Regular
checks and startup never call Groq or consume its quota.

`make env` (also run by startup/check targets) creates missing environment files.
It generates a 32-byte random hex password in root `.env`, fills an empty native
Core DATABASE_URL, and sets local config permissions to 0600. It preserves existing
non-empty custom settings. It never sources `.env` as shell code or prints passwords.
Custom database passwords must use URL-safe letters, digits, `_` or `-`, because
Compose builds the connection URL from them. Generated passwords meet this rule.
The LLM container receives neither database credentials nor the root `.env` mount.

`make down` stops this project and retains database/dependency volumes. Do not remove
database volumes to solve a password mismatch.

## Upgrade an existing checkout with the old default password

Changing POSTGRES_PASSWORD in Compose does not change the role in an initialized
Postgres volume. Before using the new stack with an old volume, run:

```sh
make db-password
make up
```

The upgrade starts the existing DB volume, uses its container-local admin socket to
change the existing role password, then atomically replaces root `.env`. It updates
the matching generated/legacy native Core URL and refreshes the DB container's
environment. It does not delete, reset or migrate business tables. Restarting Core
with `make up` loads its new credential. Custom native URLs remain untouched and
must be updated by their owner if they point at the rotated database.

The old local configuration is retained in `.env.db-password.previous`, also ignored
by Git with permissions 0600. Preserve that backup securely before moving it aside
for another rotation. If DB password alteration fails, the current `.env` stays
unchanged. A failure after the alteration but before container recreation can be
recovered with `make up`; do not restore only the old `.env`, which would mismatch
the new role password. If a previous `.env` was lost, recover the existing DB user
and database name before running the upgrade.

## Opt in: native Core/frontend with Docker DB and LLM

```sh
make native-up
cd core
uv sync --locked
uv run --frozen alembic upgrade head
uv run --frozen uvicorn core.app:app --reload --host 127.0.0.1 --port 8000 --timeout-graceful-shutdown 2
```

Run one Core per database: Core fails every run left `running` when it starts, so
stop the compose `core` service before starting a native one, and never add `--workers`.

In another terminal from the repository root:

```sh
cd frontend
npm ci
npm run dev
```

This uses `compose.yaml` plus `compose.native.yaml` to publish DB on
`127.0.0.1:5434` and LLM on `127.0.0.1:8001`. Native Core reads the generated
`core/.env`. If Core also runs in Docker, use `make native-core`; it additionally
publishes `127.0.0.1:8000` for a native frontend or API client. Select Core mode in
the frontend's local Vite settings when testing real API routes: a native frontend
still defaults to demo, unlike the Docker one.

The equivalent Compose command is:

```sh
docker compose -f compose.yaml -f compose.native.yaml up -d --build --wait db llm
```

Backend port settings in root `.env` apply only to this explicit override. After
changing native ports, update the corresponding native Core URL/LLM URL and Vite
proxy target. `make native-down` stops the opt-in stack and retains its volumes.
Stop native processes before `make up` to return to the default full Docker stack.
An occupied frontend port must be freed or FRONTEND_PORT changed.

The opt-in exposes the host route intentionally for native development. Use the
default mode on the demo laptop to close the host DB/Core route. Core and LLM still
share a service network for HTTP; this change does not claim a one-way firewall
between them. The database's default network is internal and has no egress bridge.

Compose override and interpolation behavior follow the
[Docker merge documentation](https://docs.docker.com/compose/how-tos/multiple-compose-files/merge/)
and [required-variable documentation](https://docs.docker.com/reference/compose-file/interpolation/).

## Checks

- `make setup-check`: renders both modes; checks ports, networks and credential
  placement; runs shell-bootstrap/password-upgrade tests inside the pinned Core image.
- `make check`: setup checks plus the frontend, Core and LLM checks. Core tests use
  their own `checkout_test_*` databases, not the development schema.
- `make smoke`: live Core/DB/vector, LLM input validation, frontend proxy, and LLM probes of
  `db:5432` and the formerly exposed host ports 5434/8000. These probes target the
  original default-port route; rendered config checks cover custom port settings.
  Run smoke in default mode after `make up`, without unrelated host services on
  those backend ports.

`docker compose config --quiet` can validate interpolation/merging without a daemon.
`make setup-check`, live startup, password upgrades and the full checks require a
running Docker daemon.
