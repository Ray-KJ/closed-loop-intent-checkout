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

## 429 handling and the coordinated C42 timeouts

Current rollout (2026-10-31): the Core owner accepted C42 and PR #63 merged Core's
50 s timeout and short database reads during chat calls. This branch changes both
LLM defaults and `llm/.env.example` to 45 s, and the HTTP live checkers/optional
preview to 50 s. Frontend collection/creation already allows 60 s. Existing ignored
`llm/.env` files must also use budget 45, followed by container recreation. Core
still never retries, and no route or public DTO changes here. C41 is deferred until
after the Nov 11 demo; no early-stop proposal kind is enabled.

`GroqClient` retries only transient HTTP 429, at most twice, using a valid
`Retry-After` delay (seconds or HTTP date). When the header is absent, it uses
bounded backoff (1 then 2 seconds), explicitly distinguished from an observed
server wait. A present invalid header is not guessed. Oversized-request and
daily/quota-exhaustion 429s, authentication errors, timeouts, 5xx and malformed
model output do not trigger retries. The one exception is Groq's HTTP 400
`json_validate_failed`, when generated output breaks the JSON Schema: it was random
in about 1 in 4 judge calls in the judge agreement eval, so it is retried once
within the same budget, and reported as `invalid_generation` if the retry also fails.
All completions in one endpoint, including reply repair, share a configurable
monotonic scheduling budget (`GROQ_CALL_BUDGET_SECONDS`, default 45, maximum 60).
A retry is scheduled only if its entire requested delay plus a useful network
window fits the remaining budget: `min(1 s, configured network timeout)`. The next
attempt's network timeout is clamped to the actual remainder, rather than requiring
a full configured 12 s to remain. For example, a 9 s wait may now recover under the
explicit 18 s budget if the response is quick enough. The wait itself is never shortened.

HTTPX timeouts bound individual network operations, not a strict whole-response
wall-clock deadline. The scheduling/post-response checks do not replace Core's
50-second HTTPX waiting limit, itself also per operation. Neither setting alone
guarantees a hard aggregate wall-clock deadline. Increasing Core's timeout
alone cannot override a smaller budget explicitly set in `llm/.env`; coordinate
both settings. Do not turn repeated long waits into silent
fallbacks or success.

Safe logs contain only `retry_after_seconds`, attempt, retry decision and remaining
budget, never
provider bodies, all headers, prompts or keys. A client's `longest_retry_after`
exposes the largest numeric delay observed within that check for reporting to
Core. A run with no 429 cannot establish a maximum; synthetic delay tests are not
observations of the real account's quota. Do not deliberately exhaust quota.

The concrete timeout rollout and Core owner's checklist are in
[C42](../core/contract-proposals.md#c42-bounded-provider-retries-and-coordinated-llm-call-timeouts),
accepted by the Core owner and implemented on the Core side in PR #63. Frontend
PR #61 allows 60 s for collection and creation. The earlier observations below
used the old Core/LLM 20/18 defaults or explicitly labelled isolated profiles. A
separate `invalid_response` in chat logs is not a rate-limit error and remains a
validation concern; extending a timeout does not repair model output. This branch
now handles two reproducible false positives, described below; genuinely invalid
responses still fail closed.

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
- `omitted_product_count` counts eligible deduplicated candidates cut only for
  capacity, not wrong-seller or other filtered products. The prompt makes clear
  that missing soft evidence goes to `/judge`, and that another permitted color
  is for an unfilled slot rather than speculative price/soft verification after
  a complete structurally eligible cart is known.
- The private `known_cart_feasibility` summary adds code-computed structural
  completeness, lowest same-seller total including quantity, and unit bounds.
  It uses visible shortlisted variants only. A per-slot match at different stores
  or a combined total over budget cannot claim completeness. This guides the
  agent without selecting/replacing its proposal; soft judgement and fresh
  price/stock/payment checks stay in Core.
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

### 2026-10-31 rate-limit follow-up

Branch `fix/llm-rate-limit-recovery` starts at main `bb2c092` (frontend PR #61).
It allows a retry with a shorter remaining network window, keeps the complete
server delay, and logs the remaining numeric budget. Long waits still require
the coordinated profile in draft C42; normal configuration remains LLM 18 s /
Core 20 s. Frontend already allows 60 s for collection/creation.

One additional explicit live check used the current Core vocabulary (3 categories,
42 colors, 5 sizes) and a one-off LLM container with budget 45 s, network timeout
12 s. It did not change service configuration or call purchase/signing routes:

| User turn | Observed wait before recovery | Verified draft |
|---|---|---|
| `i want to buy a black dress` | No 429 | Dress, Black; size/quantity/budget unanswered |
| `size m` | 9 s | Dress and Black retained, size M |
| `quantity 1` | 35 s | Dress, Black and M retained, quantity 1 |
| `with cat on top` | 34 s | Existing choices retained; soft requirement `cat on top` |

All four turns passed once. The last draft correctly stayed `needs_input` with
only `budget` missing. No total or unit-price cap was invented. **35 s is now the
largest observed Retry-After**, replacing the previous observed maximum of 31 s;
it is not a guaranteed upper bound. This direct collection check bypasses Core's
20 s timeout and does not prove a real Core chat can wait that long yet. It also
does not establish that all intermittent `invalid_response` errors are repaired.

### Collection validation false positives

Two deterministic before/after reproductions identified small local fixes:

- The model may repeat `values: ["M"]` and an old `quote: "size m"` on a later
  `with cat on top` turn instead of using the unchanged-size sentinel. Previously
  this always failed the fresh-quote check. Now an unrelated turn may carry only
  the EXACT already-confirmed size, or preserve an existing confirmation when
  an empty instruction has a stale quote. It cannot confirm a prefill, grant a
  different size/Any, or override a size-related edit, alternatives or reset.
  New sizes still need exact supporting evidence from the latest user message.
- `What is your budget for a black dress in size M?` previously matched the broad
  "what ... size" re-question detector. A valid answer could therefore waste a
  reply-repair call and, if that repair used similar wording, return
  `invalid_response`. The detector now targets actual requirement questions and
  explicit lists, instead of treating any later size/budget mention as a question.
  Premature signing and actual re-questions still trigger the existing bounded
  repair and fail closed if the repair remains invalid.

Neither fix adds model calls or retries invalid provider output. Internal safe
stage labels now identify provider envelope/schema, collection switch,
confirmations, size, colors, budget or reply failures. Logs include only those
code labels, never user text, provider bodies or credentials. The public
`503 llm_unavailable` DTO and Core behavior are unchanged.

The older production logs had no stage labels, so we cannot prove that their
intermittent errors came from either false positive. Wrong schemas, unsupported
size claims, invalid confirmations and unsafe replies must still be refused;
`invalid_response` is not globally disabled or guaranteed never to occur again.

Verification after these fixes: Ruff passed and all **522 offline tests** passed,
including the 429 regressions and unchanged/changed/unconfirmed/reset size cases.
One additional live sequence, `i want to buy a black dress` → `m` → `1` →
`with cat on top`, passed all four turns with the real 42-color vocabulary in an
isolated 45 s container. The last three turns recovered waits of 9, 34 and 35 s.
Dress/Black/M/quantity 1 remained intact, the cat requirement was added, and only
the missing budget was requested. This remains a direct collection test, not
evidence that Core's current 20 s configuration can handle those waits.

### Coordinated defaults and agent selection follow-up

Branch `fix/llm-agent-selection` starts at `f8bc276` (Core PR #63 merged). Source
defaults, the example and this laptop's ignored `llm/.env` now use budget 45 s;
the running LLM and Core containers were recreated and report 45/50 respectively.
The five HTTP live checkers and optional preview use a shared 50 s client timeout.
The per-operation Groq timeout remains 12 s; explicit smaller endpoint budgets
remain supported and covered by the 18 s regression tests.

Fixing `omitted_product_count` alone and clarifying the prompt did not immediately
fix the live pick regression: one response acknowledged that 2400 × 2 = 4800 fit
the 5000-cent total, but still debated the correct 2500-cent search bound and
searched again. The structural feasibility summary supplies those computations
without granting soft/stock/payment approval or forcing any action.

Verification: **535 LLM offline tests plus 14 preview tests (549 total) passed**;
LLM Ruff and the shared scripts' Core-configured Ruff checks passed. Then the
unchanged strict `make llm-agent-check` passed all four real Groq cases once:
search, pick, rejected-filter recovery and empty-result follow-up. The focused
pick check also passed after the summary was added. These are synthetic proposal
checks, not a new real-catalog checkout or a guarantee of all future model answers.

No public DTO or Core implementation changed in this follow-up. C41 remains
deferred until after the demo. Store-control chat guidance, price-panel labels
and the C39 frontend review are separate frontend work.
