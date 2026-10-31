"""Prompt-only history compaction. Public requests and Core's evidence stay intact."""

import re

MAX_PRODUCTS = 12
MAX_TEXT = 500


def unit_bound(slot, max_total):
    caps = [
        value
        for value in (
            slot.hard.max_price,
            (max_total // slot.hard.qty if max_total is not None else None),
        )
        if value is not None
    ]
    return min(caps) if caps else None


def eligible(product, variant, slot, request):
    hard = slot.hard
    cap = unit_bound(slot, request.max_total)
    return (
        (request.seller_allowlist is None or product.seller_id in request.seller_allowlist)
        and (hard.category is None or product.category == hard.category)
        and (hard.color is None or variant.color in hard.color)
        and (hard.size is None or variant.size == hard.size)
        and (cap is None or variant.price <= cap)
    )


def known_products(request):
    products = {}
    for entry in request.history:
        if not entry.rejections and isinstance(entry.proposal, dict):
            if entry.proposal.get("kind") == "search":
                for product in entry.results:
                    previous = products.get(product.product_id)
                    if previous is not None:
                        variants = {variant.variant_id: variant for variant in previous.variants}
                        variants.update(
                            {variant.variant_id: variant for variant in product.variants}
                        )
                        product = product.model_copy(update={"variants": list(variants.values())})
                    products[product.product_id] = product
    return list(products.values())


def compact_request(request):
    envelope = request.model_dump(exclude={"history"})
    products = known_products(request)
    candidates = []
    for product in products:
        variants = {
            variant.variant_id: variant.model_dump(include={"variant_id", "color", "size", "price"})
            for variant in product.variants
            if any(eligible(product, variant, slot, request) for slot in request.slots)
        }
        if variants:
            candidates.append((product, list(variants.values())))

    def rank(candidate):
        product, variants = candidate
        words = set(re.findall(r"\w+", (product.prod_name + " " + product.detail_desc).casefold()))
        wanted = set(
            re.findall(
                r"\w+",
                " ".join(soft.text for slot in request.slots for soft in slot.soft).casefold(),
            )
        )
        return (
            -len(words & wanted),
            min(variant["price"] for variant in variants),
            product.product_id,
        )

    # Reserve the best option per slot/seller before filling remaining places.
    # This keeps a common seller visible for multi-slot carts.
    ordered = sorted(candidates, key=rank)
    reserved = []
    for slot in request.slots:
        sellers = set()
        for candidate in ordered:
            product, _ = candidate
            if product.seller_id not in sellers and any(
                eligible(product, variant, slot, request) for variant in product.variants
            ):
                sellers.add(product.seller_id)
                if candidate not in reserved:
                    reserved.append(candidate)
    selected = (reserved + [item for item in ordered if item not in reserved])[:MAX_PRODUCTS]
    envelope["products"] = [
        {
            "product_id": product.product_id,
            "prod_name": product.prod_name[:160],
            "category": product.category,
            "seller_id": product.seller_id,
            "detail_desc": product.detail_desc
            if len(product.detail_desc) <= MAX_TEXT
            else (
                product.detail_desc[:350]
                + " [listing excerpt; not complete] "
                + product.detail_desc[-150:]
            ),
            "variants": variants,
        }
        for product, variants in selected
    ]
    # Excluded sellers/variants are not unseen alternatives. Count only eligible
    # candidates removed by the prompt's capacity limit, after deduplication.
    envelope["omitted_product_count"] = len(candidates) - len(selected)
    envelope["known_cart_feasibility"] = cart_feasibility(request, selected)
    envelope["history"] = []
    for entry in request.history:
        proposal = entry.proposal
        if isinstance(proposal, dict):
            proposal = {key: value for key, value in proposal.items() if key != "rationale"}
        envelope["history"].append(
            {
                "proposal": proposal,
                "rejections": entry.rejections,
                "result_count": len(entry.results) if not entry.rejections else 0,
                "result_product_ids": [product.product_id for product in entry.results]
                if not entry.rejections
                else [],
            }
        )
    return envelope


def cart_feasibility(request, selected):
    """A structural snapshot, never a stock/soft check or checkout approval.

    The cheapest eligible variant per slot proves whether ANY same-seller cart
    in the visible shortlist can meet the combined total. It does not choose a
    cart for the model or override Core's fresh checks.
    """
    totals = []
    for seller in {product.seller_id for product, _ in selected}:
        prices = []
        for slot in request.slots:
            options = [
                variant.price
                for product, _ in selected
                if product.seller_id == seller
                for variant in product.variants
                if eligible(product, variant, slot, request)
            ]
            if not options:
                break
            prices.append(min(options) * slot.hard.qty)
        if len(prices) == len(request.slots):
            totals.append(sum(prices))
    lowest = min(totals) if totals else None
    return {
        "complete": lowest is not None
        and (request.max_total is None or lowest <= request.max_total),
        "lowest_total_cents": lowest,
        "unit_limits_cents": {
            slot.id: unit_bound(slot, request.max_total) for slot in request.slots
        },
    }


def bounded_searches(request, slots):
    return [
        {
            "q": None,
            "category": slot.hard.category,
            "color": color,
            "size": slot.hard.size,
            "max_price": unit_bound(slot, request.max_total),
        }
        for slot in slots
        for color in (slot.hard.color or [None])
    ]


def exhausted_search(request):
    """After empty broad searches, stop spending model calls or relaxing signed caps.

    Core's current protocol still needs 12 steps to finish no_match. Reusing a
    known empty legal search is not an early-stop action or provider fallback.
    """
    products = known_products(request)
    missing = [
        slot
        for slot in request.slots
        if not any(
            eligible(product, variant, slot, request)
            for product in products
            for variant in product.variants
        )
    ]
    if not request.history or not missing:
        return None
    tested = [
        entry.proposal.get("filters")
        for entry in request.history
        if not entry.rejections
        and not entry.results
        and isinstance(entry.proposal, dict)
        and entry.proposal.get("kind") == "search"
    ]
    choices = bounded_searches(request, missing)
    # Only enter this deterministic tail after a canonical, accepted empty search.
    if not any(choice in tested for choice in choices):
        return None
    for choice in choices:
        if choice not in tested:
            return choice, "Try an unsearched permitted color within the signed spending limits."
    return choices[-1], (
        "The bounded searches returned no products. No purchase is proposed; "
        "Core owns the no-match outcome and step limit."
    )
