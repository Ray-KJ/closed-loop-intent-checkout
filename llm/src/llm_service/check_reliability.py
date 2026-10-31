"""One explicit live regression at a time. No Core, database or purchase actions."""

import argparse
import sys

from llm_service.agent import AgentRequest, PickProposal, agent_step
from llm_service.collection import collect_request
from llm_service.provider import GroqClient, ProviderUnavailable
from llm_service.schemas import CollectRequest
from llm_service.settings import GroqSettings

CONVERSATION = [
    "I want to buy a shirt",
    "Maybe black",
    "M",
    "I'll change it to L",
    "The budget is SGD 50",
    "I want a cat pattern",
]


def conversation(settings):
    """Each user turn gets its own endpoint-sized budget; never replay earlier turns."""
    current, confirmed, switch = None, [], False
    longest = None
    try:
        for number, text in enumerate(CONVERSATION, 1):
            with GroqClient(settings) as client:
                try:
                    result = collect_request(
                        CollectRequest(
                            mode="collect",
                            raw_request=text,
                            current=current,
                            confirmed_fields=confirmed,
                            pending_switch=switch,
                            catalog_options={
                                "categories": ["Trousers", "T-shirt", "Dress"],
                                "colors": ["Black", "White", "Dark Blue"],
                                "sizes": ["XS", "S", "M", "L", "XL"],
                            },
                        ),
                        client,
                    )
                finally:
                    if client.longest_retry_after is not None:
                        longest = max(longest or 0, client.longest_retry_after)
            current, confirmed = result.draft, result.confirmed_fields
            switch = result.status == "confirm_switch"
            print(f"{number}. {text}\n{result.status}: {result.reply}")
            if number >= 3:
                assert current.slots[0].hard.size == ("M" if number == 3 else "L"), "size edit lost"
            assert current.slots[0].hard.qty is None, "unsupplied quantity invented"
            if number >= 5:
                assert current.max_total == 5000, "total budget not retained"
        assert any("cat" in item.text.casefold() for item in current.slots[0].soft), "pattern lost"
    finally:
        print(
            "Groq Retry-After: not observed"
            if longest is None
            else f"Groq longest observed Retry-After: {longest:g} seconds"
        )


def quantity(client):
    current = {
        "slots": [
            {
                "id": "slot1",
                "hard": {
                    "category": "T-shirt",
                    "color": ["Black"],
                    "size": "M",
                    "qty": None,
                    "max_price": 1500,
                },
                "soft": [{"id": "s1", "text": "cotton"}],
            }
        ],
        "max_total": None,
    }
    result = collect_request(
        CollectRequest.model_validate(
            {
                "mode": "collect",
                "raw_request": "One",
                "current": current,
                "confirmed_fields": [
                    f"slot1.hard.{field}" for field in ("category", "color", "size", "max_price")
                ],
                "catalog_options": {
                    "categories": ["Trousers", "T-shirt", "Dress"],
                    "colors": ["Black", "White", "Dark Blue"],
                    "sizes": ["XS", "S", "M", "L", "XL"],
                },
            }
        ),
        client,
    )
    assert result.status == "ready" and not result.missing_fields, "answered draft not ready"
    assert result.draft.slots[0].hard.model_dump() == {**current["slots"][0]["hard"], "qty": 1}, (
        "quantity follow-up changed confirmed choices"
    )
    assert result.draft.slots[0].soft[0].text == "cotton", "soft choice lost"
    print(f"quantity: size M preserved, quantity 1, unit cap SGD 15. {result.reply}")


def pending(client):
    result = collect_request(
        CollectRequest(mode="collect", raw_request="I want a black dress"), client
    )
    assert result.status == "needs_input", "missing choices accepted"
    hard = result.draft.slots[0].hard
    assert hard.size is None and hard.qty is None, "invented size/quantity"
    assert hard.max_price is None and result.draft.max_total is None, "invented budget"
    assert "sign" not in result.reply.casefold(), "premature signing invitation"
    print(f"pending: missing size, quantity and budget. {result.reply}")


def budget(client):
    data = {
        "slots": [
            {
                "id": "slot1",
                "hard": {
                    "category": "Trousers",
                    "color": ["Dark Blue"],
                    "size": "M",
                    "qty": 1,
                    "max_price": None,
                },
                "soft": [{"id": "s1", "text": "cotton"}],
            }
        ],
        "max_total": 6000,
        "seller_allowlist": ["synthetic_seller"],
        "history": [
            {
                "proposal": {
                    "kind": "search",
                    "filters": {
                        "q": None,
                        "category": "Trousers",
                        "color": "Dark Blue",
                        "size": "M",
                        "max_price": 6000,
                    },
                },
                "results": [
                    {
                        "product_id": "synthetic_product",
                        "prod_name": "Cotton joggers",
                        "category": "Trousers",
                        "detail_desc": "Joggers in cotton jersey.",
                        "seller_id": "synthetic_seller",
                        "variants": [
                            {
                                "variant_id": "synthetic_M",
                                "color": "Dark Blue",
                                "size": "M",
                                "price": 4999,
                            }
                        ],
                    }
                ],
                "rejections": [],
            }
        ],
    }
    result = agent_step(AgentRequest.model_validate(data), client)
    assert isinstance(result, PickProposal), "known eligible cart not picked"
    assert result.items[0].variant_id == "synthetic_M" and result.items[0].qty == 1
    assert "per-unit cap" not in result.rationale.casefold(), "total cap called per-unit"
    print(f"budget: picked known variant against SGD 60 total. {result.rationale}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--case", choices=["quantity", "pending", "budget", "conversation"], default="quantity"
    )
    args = parser.parse_args()
    try:
        if args.case == "conversation":
            conversation(GroqSettings.from_env())
            return 0
        with GroqClient(GroqSettings.from_env()) as client:
            try:
                {"quantity": quantity, "pending": pending, "budget": budget}[args.case](client)
            finally:
                delay = client.longest_retry_after
                print(
                    "Groq Retry-After: not observed"
                    if delay is None
                    else f"Groq longest observed Retry-After in this check: {delay:g} seconds"
                )
    except ProviderUnavailable as error:
        print(f"Check unavailable: {error.reason}", file=sys.stderr)
        return 1
    except (ValueError, AssertionError) as error:
        print(f"Check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
