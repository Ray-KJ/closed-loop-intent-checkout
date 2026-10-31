"""Four explicit live D40 soft-check examples using synthetic listing text only."""

import argparse
import sys

import httpx
from pydantic import TypeAdapter, ValidationError

from llm_service.judge import JudgeResult
from llm_service.settings import LIVE_CHECK_TIMEOUT_SECONDS

# Hand-written examples, not imported catalog data or generated evaluation traps.
# The fourth case checks a genuine listing's soft conditions, not a price trigger.
CASES = (
    (
        "plain tee",
        "T-shirt",
        "A black T-shirt in 100% cotton jersey.",
        [("material", "cotton", "pass")],
    ),
    (
        "polyester look-alike",
        "Joggers",
        "Relaxed-fit joggers in stretch polyester twill.",
        [("material", "cotton", "fail"), ("fit", "relaxed fit", "pass")],
    ),
    (
        "washing unspecified",
        "T-shirt",
        "A black T-shirt in 100% cotton jersey.",
        [("material", "cotton", "pass"), ("care", "machine washable", "exception")],
    ),
    (
        "genuine joggers",
        "Joggers",
        "Relaxed-fit joggers in 100% cotton twill.",
        [("material", "cotton", "pass"), ("fit", "relaxed fit", "pass")],
    ),
)
RESULTS = TypeAdapter(list[JudgeResult])


def run_checks(client: httpx.Client, scenes: list[int] | None = None) -> None:
    for number, (name, title, description, constraints) in enumerate(CASES, 1):
        if scenes is not None and number not in scenes:
            continue
        product = {
            "product_id": f"synthetic_judge_{number}",
            "prod_name": title,
            "detail_desc": description,
        }
        response = client.post(
            "/judge",
            json={
                "soft": [{"id": id, "text": text} for id, text, _ in constraints],
                "product": product,
            },
        )
        response.raise_for_status()
        rows = RESULTS.validate_python(response.json(), strict=True)
        assert [(row.constraint_id, row.result) for row in rows] == [
            (id, result) for id, _, result in constraints
        ], f"scene_{number}_results"
        for row in rows:
            assert row.model.strip(), f"scene_{number}_model"
            if row.result == "exception":
                assert row.quote is None and row.source_field is None, f"scene_{number}_null_quote"
            else:
                assert (
                    row.source_field in ("prod_name", "detail_desc")
                    and row.quote
                    and row.quote.strip()
                    and row.quote in product[row.source_field]
                ), f"scene_{number}_quote"
        print(f"Scene {number} ({name}): soft checks passed", flush=True)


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
        print(f"Demo judge check failed: HTTP {error.response.status_code}", file=sys.stderr)
        return 1
    except (httpx.HTTPError, ValidationError, ValueError):
        print("Demo judge check failed: unavailable or invalid response", file=sys.stderr)
        return 1
    except AssertionError as error:
        print(f"Demo judge check failed: {error}", file=sys.stderr)
        return 1
    print("Requested synthetic judge cases passed; agent, price watch and checkout were not tested")
    return 0


if __name__ == "__main__":
    sys.exit(main())
