"""The agent: what proposes the next search or pick of a run (D6, contracts §5 "Core <-> LLM
service").

An Agent answers one `/agent/step` request, `{slots, max_total, seller_allowlist, history:
[{proposal, results, rejections}]}`, with one proposal. It only proposes; Core checks and
runs it. Each history entry's `rejections` is why Core did not run that step (`[]` when it
ran): a rejected search, pick or kind is a step the agent can correct.

A run's agent is the LLM service's `/agent/step` (llm.LLMAgent). ScriptedAgent is the test
stand-in: tests pass it, and no production path selects it. It is deterministic and does
no I/O: one search per slot, in slot order, filtered exactly by the slot's hard
constraints; then a pick of each slot's cheapest variant from its own search, ties by
variant_id. If any slot's search found nothing, it repeats slot 0's search, so a run with
nothing to pick reaches the step cap. It picks only from products whose `seller_id` is in
`seller_allowlist` (every product when it is null). Core's run search already keeps only
those sellers (C37), so this is a second guard, and the rule engine still checks the seller.

Lines marked `# rule:` are each guarded by a deletion test.
"""

from collections.abc import Mapping
from typing import Protocol

_RATIONALE = "Scripted agent: search each slot by its hard constraints, then pick the cheapest."


class Agent(Protocol):
    def step(self, request: dict) -> dict: ...


class ScriptedAgent:
    def step(self, request: dict) -> dict:
        slots, history = request["slots"], request["history"]
        if len(history) < len(slots):
            return _search(slots[len(history)], request["max_total"])
        allowed = request["seller_allowlist"]
        candidates = []
        for entry in history[: len(slots)]:
            products = entry["results"]
            products = [p for p in products if allowed is None or p["seller_id"] in allowed]  # noqa: E501  # rule: agent_seller_allowlist
            candidates.append([variant for product in products for variant in product["variants"]])
        if not all(candidates):
            return _search(slots[0], request["max_total"])
        items = [
            {
                "slot": slot["id"],
                "variant_id": _cheapest(variants)["variant_id"],
                "qty": slot["hard"]["qty"],
            }
            for slot, variants in zip(slots, candidates, strict=True)
        ]
        return {"kind": "pick", "items": items, "rationale": _RATIONALE}


def _search(slot: Mapping, max_total: int | None) -> dict:
    hard = slot["hard"]
    max_price = hard["max_price"] if hard["max_price"] is not None else max_total
    colors = list(hard["color"] or [])
    colors.sort()  # rule: search_color_sorted
    filters = {
        "category": hard["category"],
        "color": colors[0] if colors else None,
        "size": hard["size"],
        "max_price": max_price,
    }
    return {"kind": "search", "filters": filters, "rationale": _RATIONALE}


def _cheapest(variants: list[dict]) -> dict:
    ordered = list(variants)
    ordered.sort(key=lambda variant: variant["variant_id"])  # rule: cheapest_tie_by_id
    ordered.sort(key=lambda variant: variant["price"])  # rule: cheapest_first
    return ordered[0]
