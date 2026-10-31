# LLM reliability fixes for the Core demo

Branch: `fix/llm-demo-reliability`. Public parse/collect/judge/agent DTOs are unchanged.
Core's live HTTP agent is already merged (PR #52); it does not use a scripted fallback.

## Collection regressions

- A model quoting an unrelated quantity answer (`One`) with empty size values
  cannot clear a previously confirmed M or explicit Any. Explicit size/reset
  requests and multi-size ambiguity still clear confirmation. Unconfirmed prefill
  does not become permission. The nullable quantity remains chat-only.
- Readiness/missing fields are computed after normalization. A premature signing
  invitation is repaired against this computed state, in the user's language.
  Restored size confirmations also trigger a repair so the text does not ask for
  a size already supplied. This is at most one extra completion; a still unsafe
  repair returns unavailable rather than a misleading success. Consistent replies
  incur no extra call. This is a guard for common invitation wording, not proof
  of arbitrary natural-language correctness; keep reviewing real conversations.
- Standalone English/Chinese total-budget edits are grounded in code: they update
  `max_total` and keep the sanitized current draft/confirmations otherwise intact.
  A total of SGD 50 cannot become an invented per-item cap. Negations, dual caps,
  hypothetical and multi-clause requests remain model extraction, not regex edits.
  Replies re-asking a confirmed size or an unnecessary extra budget are repaired.

## 429 handling and the 20-second Core timeout

`GroqClient` retries only transient HTTP 429, at most twice, using a valid
`Retry-After` delay (seconds or HTTP date). When the header is absent, it uses
bounded backoff (1 then 2 seconds), explicitly distinguished from an observed
server wait. A present invalid header is not guessed. Oversized-request and
daily/quota-exhaustion 429s, authentication errors, timeouts, 5xx and malformed
model output do not trigger retries.
All completions in one endpoint, including reply repair, share a configurable
monotonic scheduling budget (`GROQ_CALL_BUDGET_SECONDS`, default 18, maximum 60).
A retry is scheduled only if its entire requested
delay plus the configured network timeout fits the remaining budget. With the
default 12-second network timeout, that usually permits only short delays below
about six seconds. Longer delays fail safely; they are never shortened to fit.

HTTPX timeouts bound individual network operations, not a strict whole-response
wall-clock deadline. The scheduling/post-response checks do not replace Core's
20-second timeout, which remains the final outer limit. Increasing Core's timeout
alone does not increase this service's default 18-second retry budget; coordinate
both settings. Do not turn repeated long waits into silent
fallbacks or success.

Safe logs contain only `retry_after_seconds`, attempt and retry decision, never
provider bodies, all headers, prompts or keys. A client's `longest_retry_after`
exposes the largest numeric delay observed within that check for reporting to
Core. A run with no 429 cannot establish a maximum; synthetic delay tests are not
observations of the real account's quota. Do not deliberately exhaust quota.

Provider references: [Groq rate limits](https://console.groq.com/docs/rate-limits),
[Retry-After syntax](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Retry-After).

## Smaller agent prompts and repeated searches

- The public full Core history remains unchanged. Only the private prompt is
  compacted: signed fields are preserved, listing facts are deduplicated, latest
  prices replace old values, and variants discovered in separate color searches
  remain available. Rejected results never become candidates.
- Images/arbitrary metadata/old rationales are omitted. A bounded shortlist keeps
  structurally eligible candidates, with slot/seller coverage, names and listing
  excerpts. Excerpts/omissions are marked; they are not proof of soft fit or
  exhaustive catalog coverage. `/judge` still receives the full listing from Core.
- Both signed caps stay separate. The derived unit search bound uses total/qty
  only for search/shortlisting. Core still performs every pick and payment check;
  shape-valid bad picks remain visible for Core rejection.
- After an accepted empty canonical search, remaining permitted colors are tried
  without another model call. Once those searches are empty, the service reuses
  an empty bounded search without relaxing constraints or spending more Groq
  quota. This is normal planning, not a fallback after provider failure.
- **Still needs Core agreement:** early `no_match` before the 12-step cap. C41 is
  proposed in `core/contract-proposals.md`, not enabled. No stop kind, empty pick
  or fake outage is emitted. No Core implementation or signed schema was changed.

The collection prompt is also shortened (`collect-v11`) and its data envelope
uses compact JSON. Shared size/color/soft policies are retained. A generic shirt
request stays pending while asking whether the shopper means T-shirt; it is not
silently treated as a supported button-down shirt or quantity one.

## Verification

`make llm-check` uses fake transports only. Real provider checks are opt-in; run
one case at a time so a small free-tier token allowance has time to recover:

```sh
docker compose run --rm --no-deps -T llm uv run --frozen python -m llm_service.check_reliability --case quantity
docker compose run --rm --no-deps -T llm uv run --frozen python -m llm_service.check_reliability --case pending
docker compose run --rm --no-deps -T llm uv run --frozen python -m llm_service.check_reliability --case budget
```

These checks do not call Core, create mandates, sign, import/reset a database or
move funds. Report the cases and any actual Retry-After observation separately
from offline test counts. Importing the real catalog and D40 end-to-end purchase
scenes remain separate verification steps; no database reset is part of this fix.

Verified 2026-10-31: **455 offline tests and Ruff pass**. Separate live Groq cases
passed for quantity-only preservation of M, asking incomplete dress requirements,
and a known joggers pick correctly describing SGD 60 as a total cap.

The user-requested conversation is reproducible with the same synthetic vocabulary
(three colors, not the production catalog). The command stops at an unrecovered
error; it does not replay previous turns or run purchases:

```sh
docker compose run --rm --no-deps -T -e GROQ_CALL_BUDGET_SECONDS=45 llm uv run --frozen python -m llm_service.check_reliability --case conversation
```

Live observations and their limits:

- An initial collection request returned 429 without a usable Retry-After. A
  subsequent tiny probe and the same collection request later returned 200; the
  cause of that first 429 was not established. Missing-header bounded backoff is
  covered by offline transport/endpoint tests, not claimed as this call's recovery.
- With the shorter prompt and an isolated 45-second budget, all six turns got
  responses; four real 429s (29–30 seconds) recovered by honoring their headers.
  This run exposed an incorrect unit-budget interpretation and redundant size/
  budget questions. It was not counted as a full semantic pass.
- A subsequent run observed a **31-second Retry-After**, recovered, and preserved
  M→L. The budget-only guard and reply guard were then verified by separately
  replaying the final budget/pattern turns: `max_total=5000`, unit cap still null,
  Black/L retained, cat pattern stored separately, qty still null. Short real
  waits of 3 and 5 seconds also recovered. The replies ask category/quantity only.
- Generic 'shirt' needs T-shirt confirmation, and no quantity was supplied, so
  the final draft correctly remains `needs_input`. No authorization was signed.
- **31 seconds is the largest observed server wait in these checks, not a fixed
  Groq limit.** It cannot fit Core's current 20-second timeout. Proposed rollout:
  Core timeout >= 50 s, LLM budget 45 s, network timeout 12 s, coordinated before
  enabling the larger LLM budget. The default remains 18/20. No Core timeout code,
  running-service environment, database or financial state was changed here.

The direct LLM-container checks bypass Core's timeout and do not establish Core
end-to-end success. Full D40 scenes and real-catalog purchases remain separate.
