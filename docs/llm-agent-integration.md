# LLM agent endpoint and Core wiring handoff

`POST /agent/step` is implemented in the LLM service using the existing contract
(§5, C28/C32/C33). No contract or signed mandate fields change in this work.
Core still uses `ScriptedAgent` by default in `core/app.py`. Implementing the
endpoint alone does not switch frontend purchases to the real model agent.

## Protocol

Core posts the orchestrator's existing request unchanged:

```json
{
  "slots": [{
    "id": "slot1",
    "hard": {"category": "Trousers", "color": ["Dark Blue"], "size": "M", "qty": 2, "max_price": 3000},
    "soft": [{"id": "s1", "text": "cotton"}]
  }],
  "max_total": 5000,
  "seller_allowlist": ["sel_example"],
  "history": []
}
```

The response is one proposal, not a wrapper or full loop:

```json
{"kind": "search", "filters": {"q": null, "category": "Trousers", "color": "Dark Blue", "size": "M", "max_price": 2500}, "rationale": "Search within both caps."}
```

After Core performs a search, it sends all history back, including each original
proposal, returned product objects and `rejections`. A successful search has
`rejections: []`; a rejected action's result list is empty. The endpoint can then
propose a complete cart:

```json
{"kind": "pick", "items": [{"slot": "slot1", "variant_id": "var_example_M", "qty": 2}], "rationale": "Choose a known matching variant from the allowed seller."}
```

These ids/text are synthetic examples. The actual pick must use returned catalog
ids. The LLM response has no `model` field; that field remains required per row
on `/judge`. Rationale is display text, never HTML or executable instructions.

## Core work still needed

1. Supply an HTTP implementation of `core.agent.Agent.step(request)` that posts
   the request to `/agent/step` using Core's existing LLM-service HTTP client.
   Keep fake/injected agents for offline Core tests; choose the production default
   explicitly. The LLM service must not call Core to obtain history or search.
2. Handle network timeout/errors, non-2xx, non-JSON and malformed response shapes
   as an unavailable agent. Do not silently fall back to `ScriptedAgent` after
   provider failure. Keep retries out of the adapter.
3. Add the orchestrator's unavailable-agent failure mapping. It currently catches
   all execution errors as `internal_error`; raising `LLMUnavailable` alone would
   therefore still produce `internal_error`. The contract's provider-failure path
   needs run failure reason `llm_unavailable` and the corresponding event. Test
   this separately from internal errors and the different `/judge` outage path
   (which creates exception rows rather than failing the agent call).
4. Keep `_rejections` and the full history feedback loop. LLM output validation is
   structural only: a well-shaped unknown variant, unfilled slot, wrong quantity,
   or mixed-seller pick must still reach Core's existing checks. Do not normalize
   a bad pick into a valid purchase. Every rejected action still counts toward
   Core's 12-step limit.
5. Keep catalog search/exclusion, fresh pricing/stock, seller/hard checks, `/judge`,
   hashing, approval, payment and event logging in Core. The prompt's selection
   rules do not replace these gates. Test multi-slot same-seller/budget behaviour
   even while the frontend presents one product slot.

## Verification and rollout

- `make llm-check`: fake-provider endpoint and parsing/judging regression tests;
  no real model requests or payment.
- `make llm-agent-check`: four live synthetic proposal cases (search, permitted
  pick, rejection recovery, empty search); no Core actions or database writes.
- `check_agent --case multi`: optional fifth live case for a common-seller cart.
- `make smoke`: invalid input returns 422 on all three LLM endpoints without
  consuming quota; it does not prove provider readiness or agent wiring.
- After Core wiring, use the D40 integrated scenarios to test real orchestration,
  quote-backed judgement, stock/price races and payment outcomes. The synthetic
  proposal examples alone do not establish these or general agent accuracy.

The merged collection decision is a separate integration task: frontend chat must
call `/intents/collect`, and deferred C35 means `size_allowlist` is not supported
by Core. This endpoint accepts formal single-size mandates only. Do not broaden
the signed types as a side effect of agent wiring.
