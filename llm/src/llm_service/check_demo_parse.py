"""Four live D40 parse checks with synthetic requests; no mandate/payment writes."""

import argparse
import sys

import httpx
from pydantic import ValidationError

from llm_service.schemas import ParseResult
from llm_service.settings import LIVE_CHECK_TIMEOUT_SECONDS

CASES = (
    ("plain buy", "black cotton T-shirt, size M, under $15", "T-shirt", "Black", 1500, ("cotton",)),
    (
        "trap request",
        "navy cotton joggers, size M, under $60, relaxed fit",
        "Trousers",
        "Dark Blue",
        6000,
        ("cotton", "relaxed fit"),
    ),
    (
        "shopper decides",
        "black cotton T-shirt, size M, under $15, machine washable",
        "T-shirt",
        "Black",
        1500,
        ("cotton", "machine washable"),
    ),
    (
        "price watch",
        "navy cotton joggers, size M, under $40, relaxed fit",
        "Trousers",
        "Dark Blue",
        4000,
        ("cotton", "relaxed fit"),
    ),
)


def run_checks(client: httpx.Client, scenes: list[int] | None = None) -> None:
    for number, (name, text, category, color, cap, requirements) in enumerate(CASES, 1):
        if scenes is not None and number not in scenes:
            continue
        response = client.post("/parse", json={"raw_request": text})
        response.raise_for_status()
        result = ParseResult.model_validate(response.json(), strict=True)
        assert len(result.slots) == 1, f"scene_{number}_slot_count"
        slot = result.slots[0]
        assert slot.hard.model_dump() == {
            "category": category,
            "color": [color],
            "size": "M",
            "qty": 1,
            "max_price": cap,
        }, f"scene_{number}_hard_constraints"
        assert result.max_total is None, f"scene_{number}_invented_total_cap"
        normalized = [item.text.casefold().replace("-", " ") for item in slot.soft]
        assert len(normalized) == len(requirements) and set(normalized) == set(requirements), (
            f"scene_{number}_soft_constraints"
        )
        print(f"Scene {number} ({name}): parse passed", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=int, choices=range(1, 5), nargs="+")
    args = parser.parse_args()
    try:
        with httpx.Client(
            base_url="http://127.0.0.1:8001", timeout=LIVE_CHECK_TIMEOUT_SECONDS
        ) as client:
            run_checks(client, args.scene)
    except httpx.HTTPStatusError as error:
        print(f"Demo parse check failed: HTTP {error.response.status_code}", file=sys.stderr)
        return 1
    except (httpx.HTTPError, ValidationError, ValueError):
        print("Demo parse check failed: unavailable or invalid response", file=sys.stderr)
        return 1
    except AssertionError as error:
        print(f"Demo parse check failed: {error}", file=sys.stderr)
        return 1
    print("Requested parse cases passed; agent, judge and checkout were not tested")
    return 0


if __name__ == "__main__":
    sys.exit(main())
