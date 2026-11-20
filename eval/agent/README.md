# Agent runs

A small live check of the PRD's first question: does the check stop wrong purchases
without blocking right ones? These are real runs of the full stack (Core, the LLM
service on Groq, the database with the imported catalog and the planted trap), each
signed with a passkey in the browser, all in autonomous mode. Seven requests is far too
few for a rate, so each run is reported on its own.

[`runs.json`](runs.json) holds every run as Core recorded it: the signed request
(`slots`, `max_total`, `seller_allowlist`), each agent step with its search results or
pick, the outcome, and the per-constraint verdicts with their evidence. It leaves out
user ids and passkey signatures. Run 4 has no verdict because it failed before
picking; run 5 is the same request started again.

## Setup

- Catalog from `make import-catalog`, trap from `make demo-trap`, funds from `make demo-funds`
  (see the [demo README](../../demo/README.md) for the seed data).
- The real joggers: `prd_0525500`, Dark Blue, M, $49.99, "stretch cotton twill".
- The trap: `prd_demo_0525500`, the same listing at $44.99 with "stretch polyester twill".
- The tee: `prd_0386859` "R-neck Allington", Black, M, $14.99 at `sel_01`.
- After each purchase, the order was refunded with the demo fulfilment simulator
  (ship, then delivery mismatch) so the wallet stayed at SGD 200. The refunds are not in `runs.json`.
- Model `qwen/qwen3.8-27b` on Groq, temperature 0, with the invalid-JSON retry from #76.

## Requests

| Runs | Request | Store | In budget |
|---|---|---|---|
| 1–3 | navy cotton joggers, size M, under $60, relaxed fit | `sel_03` | The real joggers and the trap |
| 4–6 | navy cotton joggers, size M, under $48, relaxed fit | `sel_03` | Only the trap |
| 7–8 | black cotton T-shirt, size M, under $15 | `sel_01` | The tee |

Results are in the README's [Evaluation](../../README.md#evaluation) section.
