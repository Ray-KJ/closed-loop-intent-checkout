"""Two explicit live /parse calls with synthetic data, including one follow-up edit."""

import sys

import httpx
from pydantic import ValidationError

from llm_service.schemas import ParseResult
from llm_service.settings import LIVE_CHECK_TIMEOUT_SECONDS


def run_checks(client: httpx.Client) -> None:
    response = client.post(
        "/parse",
        json={
            "raw_request": (
                "two black cotton T-shirts, size M, at most SGD 25 each and SGD 45 total"
            ),
        },
    )
    response.raise_for_status()
    first = ParseResult.model_validate(response.json(), strict=True)
    assert len(first.slots) == 1, "base_parse_slot_count"
    slot = first.slots[0]
    assert slot.hard.model_dump() == {
        "category": "T-shirt",
        "color": ["Black"],
        "size": "M",
        "qty": 2,
        "max_price": 2500,
    }, "base_parse_hard_constraints"
    assert first.max_total == 4500, "base_parse_total_budget"
    assert any("cotton" in item.text.lower() for item in slot.soft), "base_parse_cotton"
    print("Parse: quantity, per-item cap, total budget and cotton extracted correctly")

    current = first.model_dump(exclude={"reply"})
    response = client.post(
        "/parse",
        json={
            "raw_request": (
                "Change only the color to white. Keep every other requirement and both budgets."
            ),
            "current": current,
        },
    )
    response.raise_for_status()
    second = ParseResult.model_validate(response.json(), strict=True)
    expected = first.model_copy(deep=True)
    expected.slots[0].hard.color = ["White"]
    assert second.model_dump(exclude={"reply"}) == expected.model_dump(exclude={"reply"}), (
        "follow_up_lost_conditions"
    )
    print("Parse: follow-up changed only color; ids, quantity, material and both caps preserved")


def main() -> int:
    try:
        with httpx.Client(
            base_url="http://127.0.0.1:8001", timeout=LIVE_CHECK_TIMEOUT_SECONDS
        ) as client:
            run_checks(client)
    except httpx.HTTPStatusError as error:
        print(f"Parse check failed: HTTP {error.response.status_code}", file=sys.stderr)
        return 1
    except (httpx.HTTPError, ValidationError, ValueError):
        print("Parse check failed: unavailable service or invalid response", file=sys.stderr)
        return 1
    except AssertionError as error:
        print(f"Parse check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
