"""The cart check: the code rules plus the LLM judge, combined into the section 3 verdict
(D7, D17, contracts §3, C28).

check_cart reads every fact it checks from the catalog, never from the agent. Rows come in
a fixed order (C28 c): for each slot in mandate order, its hard rows (category, colour,
size, max_price; a null field has no row, C28 b), then its soft rows in the slot's order;
then `max_total` and `seller_allowlist`, each only when not null. `qty` has no row.

Soft rows: one `/judge` call per item whose slot has soft constraints, sent the slot's soft
list and the listing text. The check walks the slot's list, never the judge's answer, so
every constraint gets exactly one row. Fail closed: an LLM failure, or a constraint the
judge left out, is `exception` with null evidence and null `model` (C28 e). A `pass` or
`fail` is kept only when its quote is a non-empty, exact substring of the named field of
the listing sent to the judge; otherwise it is `exception` with null evidence and the
judge's `model` (C28 d). Every row's `evidence` is an object, never null.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import operator
from collections.abc import Mapping
from datetime import UTC, datetime

import httpx
from psycopg import Connection
from psycopg.rows import dict_row

from core import llm
from core.canonical import canonical_hash
from core.llm import JudgeRow, judge
from core.mandates import _format_time

_READ_LISTINGS = (
    "SELECT v.variant_id, p.product_id, p.prod_name, p.category, p.detail_desc, v.color, v.size"
    " FROM variants v JOIN products p ON p.product_id = v.product_id"
    " WHERE v.variant_id = ANY(%s)"
)

# The evidence of a soft row no quote backs.
_NO_QUOTE = {"quote": None, "source_field": None}


def _member(value: object, limit: list) -> bool:
    return value in limit


# (hard field, evidence field, holds(value, limit)), in row order.
_HARD_CHECKS = (
    ("category", "product.category", operator.eq),  # rule: hard_category
    ("color", "variant.color", _member),  # rule: hard_color
    ("size", "variant.size", operator.eq),  # rule: hard_size
    ("max_price", "item.unit_price", operator.le),  # rule: hard_max_price
)

# (mandate field, evidence field, cart key, holds(value, limit)), in row order.
_CART_CHECKS = (
    ("max_total", "cart.total", "total", operator.le),  # rule: cart_max_total
    ("seller_allowlist", "cart.seller_id", "seller_id", _member),  # rule: cart_seller_allowlist
)

# What a failed /judge call raises; the soft rows then fail closed as `exception`.
_JUDGE_ERRORS = (
    llm.LLMUnavailable,  # rule: judge_fail_closed
)


def check_cart(
    conn: Connection, mandate: Mapping, cart: dict, *, llm: httpx.Client, now: datetime
) -> dict:
    """The section 3 verdict of a priced cart against the stored mandate.

    Never raises for an LLM failure; database errors propagate.
    """
    variant_ids = [item["variant_id"] for item in cart["items"]]
    cur = conn.cursor(row_factory=dict_row)
    listings = {row["variant_id"]: row for row in cur.execute(_READ_LISTINGS, [variant_ids])}
    items = {item["slot"]: item for item in cart["items"]}
    rows: list[dict] = []
    for slot in mandate["slots"]:
        item = items[slot["id"]]
        listing = listings[item["variant_id"]]
        rows += _hard_rows(slot, item, listing)
        rows += _soft_rows(slot, listing, llm)
    for name, field, key, holds in _CART_CHECKS:
        limit = mandate[name]
        if limit is None:
            continue
        value = cart[key]
        result = "pass" if holds(value, limit) else "fail"
        rows.append(_row(name, result, "rule_engine", {"field": field, "value": value}))
    results = {row["result"] for row in rows}
    overall = "pass"
    overall = "exception" if "exception" in results else overall  # rule: overall_exception
    overall = "fail" if "fail" in results else overall  # rule: overall_fail
    return {
        "intent_id": mandate["intent_id"],
        "cart_hash": canonical_hash(cart),
        "overall": overall,
        "constraints": rows,
        "checked_at": _format_time(now.astimezone(UTC)),
    }


def _hard_rows(slot: Mapping, item: Mapping, listing: Mapping) -> list[dict]:
    facts = {
        "category": listing["category"],
        "color": listing["color"],
        "size": listing["size"],
        "max_price": item["unit_price"],
    }
    hard = slot["hard"]
    checks = list(_HARD_CHECKS)
    checks = [check for check in checks if hard[check[0]] is not None]  # rule: hard_null_no_row
    rows = []
    for name, field, holds in checks:
        limit = hard[name]
        value = facts[name]
        result = "pass" if holds(value, limit) else "fail"
        evidence = {"field": field, "value": value}
        rows.append(_row(f"{slot['id']}.hard.{name}", result, "rule_engine", evidence))
    return rows


def _soft_rows(slot: Mapping, listing: Mapping, client: httpx.Client) -> list[dict]:
    if not slot["soft"]:
        return []
    product = {
        "product_id": listing["product_id"],
        "prod_name": listing["prod_name"],
        "detail_desc": listing["detail_desc"],
    }
    try:
        answer = judge(client, slot["soft"], product)
    except _JUDGE_ERRORS:
        answer = []
    rows = list(answer)
    rows.reverse()  # rule: judge_first_row_wins
    judged: dict[str, JudgeRow] = {row.constraint_id: row for row in rows}
    return [
        _soft_row(f"{slot['id']}.soft.{soft['id']}", judged.get(soft["id"]), product)
        for soft in slot["soft"]
    ]


def _soft_row(constraint: str, judged: JudgeRow | None, product: Mapping) -> dict:
    if judged is None:
        return _row(constraint, "exception", "llm_judge", None, model=None)
    if judged.result == "exception" or not _quote_holds(judged, product):
        return _row(constraint, "exception", "llm_judge", None, model=judged.model)
    evidence = {"quote": judged.quote, "source_field": judged.source_field}
    return _row(constraint, judged.result, "llm_judge", evidence, model=judged.model)


def _quote_holds(judged: JudgeRow, product: Mapping) -> bool:
    """The quote guard: a non-empty, exact substring of the named field of the listing."""
    checks = [
        bool(judged.quote),  # rule: quote_nonempty
        _in_listing(judged.quote, judged.source_field, product),  # rule: quote_in_listing
    ]
    return all(checks)


def _in_listing(quote: str | None, source_field: str | None, product: Mapping) -> bool:
    if not isinstance(quote, str) or source_field not in product:
        return False
    return quote in product[source_field]


def _row(
    constraint: str, result: str, actor: str, evidence: dict | None, **model: str | None
) -> dict:
    """One verdict row; a missing `evidence` is the null-quote object, never null."""
    return {
        "constraint": constraint,
        "result": result,
        "actor": actor,
        "evidence": dict(evidence if evidence is not None else _NO_QUOTE),
        **model,
    }
