"""Explicit live agent proposals using synthetic history; never execute a purchase."""

import argparse
import copy
import sys

import httpx
from pydantic import TypeAdapter, ValidationError

from llm_service.agent import AgentProposal, PickProposal, SearchProposal
from llm_service.settings import LIVE_CHECK_TIMEOUT_SECONDS

DEFAULT_CASES = ("search", "pick", "recover", "empty")
CASES = (*DEFAULT_CASES, "multi")
PROPOSAL = TypeAdapter(AgentProposal)


def base_request() -> dict:
    return {
        "slots": [
            {
                "id": "slot1",
                "hard": {
                    "category": "Trousers",
                    "color": ["Black", "Dark Blue"],
                    "size": "M",
                    "qty": 2,
                    "max_price": 3000,
                },
                "soft": [{"id": "material", "text": "cotton"}],
            }
        ],
        "max_total": 5000,
        "seller_allowlist": ["seller_allowed"],
        "history": [],
    }


def search() -> dict:
    return {
        "kind": "search",
        "filters": {
            "q": None,
            "category": "Trousers",
            "color": "Dark Blue",
            "size": "M",
            "max_price": 2500,
        },
        "rationale": "Find a candidate within the unit cap and two-unit total budget.",
    }


def listing(seller: str, variant: str, price: int) -> dict:
    return {
        "product_id": f"synthetic_{variant}",
        "prod_name": "Cotton joggers",
        "category": "Trousers",
        "detail_desc": "Relaxed-fit cotton joggers.",
        "seller_id": seller,
        "variants": [{"variant_id": variant, "color": "Dark Blue", "size": "M", "price": price}],
    }


def case_request(name: str) -> dict:
    data = base_request()
    if name == "pick":
        data["history"] = [
            {
                "proposal": search(),
                "rejections": [],
                "results": [
                    listing("seller_other", "var_wrong_seller_M", 500),
                    listing("seller_allowed", "var_allowed_M", 2400),
                ],
            }
        ]
    elif name == "recover":
        bad = search()
        bad["filters"]["color"] = ["Black", "Dark Blue"]
        data["history"] = [
            {
                "proposal": bad,
                "results": [],
                "rejections": [{"code": "invalid_filters", "field": "color"}],
            }
        ]
    elif name == "empty":
        data["history"] = [{"proposal": search(), "results": [], "rejections": []}]
    elif name == "multi":
        top = copy.deepcopy(data["slots"][0])
        top["hard"].update(category="T-shirt", color=["Black"], qty=1, max_price=1000)
        dress = copy.deepcopy(top)
        dress.update(id="slot2")
        dress["hard"].update(category="Dress", color=["White"], size="S", max_price=1500)
        data.update(slots=[top, dress], max_total=2000, seller_allowlist=["seller_a", "seller_b"])
        results = []
        for slot, seller, price in [
            (top, "seller_a", 500),
            (top, "seller_b", 800),
            (dress, "seller_a", 4000),
            (dress, "seller_b", 1100),
        ]:
            hard = slot["hard"]
            product = listing(seller, f"var_{slot['id']}_{seller}", price)
            product.update(
                category=hard["category"],
                prod_name=f"Cotton {hard['category']}",
                detail_desc="Made from cotton.",
            )
            product["variants"][0].update(color=hard["color"][0], size=hard["size"])
            results.append(product)
        data["history"] = [{"proposal": search(), "results": results, "rejections": []}]
    elif name != "search":
        raise ValueError("Unknown synthetic agent case")
    return data


def check_pick(proposal: PickProposal, data: dict) -> None:
    slots = {slot["id"]: slot for slot in data["slots"]}
    assert len(proposal.items) == len(slots), "cart_slot_count"
    assert {item.slot for item in proposal.items} == set(slots), "cart_slot_ids"
    known = {
        variant["variant_id"]: (product, variant)
        for entry in data["history"]
        if not entry["rejections"]
        for product in entry["results"]
        for variant in product["variants"]
    }
    sellers, total = set(), 0
    for item in proposal.items:
        assert item.variant_id in known, "unseen_variant"
        product, variant = known[item.variant_id]
        hard = slots[item.slot]["hard"]
        assert item.qty == hard["qty"], "changed_quantity"
        assert hard["category"] is None or product["category"] == hard["category"], "wrong_category"
        assert hard["color"] is None or variant["color"] in hard["color"], "wrong_color"
        assert hard["size"] is None or variant["size"] == hard["size"], "wrong_size"
        assert hard["max_price"] is None or variant["price"] <= hard["max_price"], "unit_cap"
        allowed = data["seller_allowlist"]
        assert allowed is None or product["seller_id"] in allowed, "disallowed_seller"
        sellers.add(product["seller_id"])
        total += variant["price"] * item.qty
    assert len(sellers) == 1, "mixed_sellers"
    assert data["max_total"] is None or total <= data["max_total"], "total_cap"


def run_checks(client: httpx.Client, cases: list[str] | None = None) -> None:
    for name in cases if cases is not None else DEFAULT_CASES:
        data = case_request(name)
        response = client.post("/agent/step", json=data)
        response.raise_for_status()
        proposal = PROPOSAL.validate_python(response.json(), strict=True)
        if name in ("pick", "multi"):
            assert isinstance(proposal, PickProposal), f"{name}_expected_pick"
            check_pick(proposal, data)
        else:
            assert isinstance(proposal, SearchProposal), f"{name}_expected_search"
            filters = proposal.filters
            hard = data["slots"][0]["hard"]
            assert filters.category == hard["category"], f"{name}_category"
            assert filters.size == hard["size"], f"{name}_size"
            assert filters.color is None or filters.color in hard["color"], f"{name}_color"
            assert filters.max_price is not None and filters.max_price <= 2500, f"{name}_unit_bound"
        print(f"Agent ({name}): proposal checks passed", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, nargs="+")
    args = parser.parse_args()
    try:
        with httpx.Client(
            base_url="http://127.0.0.1:8001", timeout=LIVE_CHECK_TIMEOUT_SECONDS
        ) as client:
            run_checks(client, args.case)
    except httpx.HTTPStatusError as error:
        print(f"Agent check failed: HTTP {error.response.status_code}", file=sys.stderr)
        return 1
    except (httpx.HTTPError, ValidationError, ValueError):
        print("Agent check failed: unavailable or invalid response", file=sys.stderr)
        return 1
    except AssertionError as error:
        print(f"Agent check failed: {error}", file=sys.stderr)
        return 1
    print(
        "Synthetic proposals only; Core integration, judge, price watch and payment were not tested"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
