"""Export vocabulary only for local LLM checks; production options come from Core.

python3 scripts/export_catalog_options.py --catalog-dir /path/to/catalog_data \
    --out llm/catalog-options.local.json
"""

import argparse
import csv
import json
from pathlib import Path


def values(path: Path, fields: tuple[str, ...]) -> dict[str, list[str]]:
    result: dict[str, set[str]] = {field: set() for field in fields}
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if not set(fields) <= set(reader.fieldnames or []):
            raise ValueError(f"{path.name} is missing required vocabulary columns")
        for row in reader:
            for field in fields:
                value = row[field]
                if not value or not value.strip() or value != value.strip():
                    raise ValueError(f"{path.name} has a blank or padded {field}")
                result[field].add(value)
    if any(not found for found in result.values()):
        raise ValueError(f"{path.name} has no vocabulary values")
    return {field: sorted(found) for field, found in result.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        products = values(args.catalog_dir / "products.csv", ("category",))
        variants = values(args.catalog_dir / "variants.csv", ("color", "size"))
        options = {
            "categories": products["category"],
            "colors": variants["color"],
            "sizes": [size for size in ("XS", "S", "M", "L", "XL") if size in variants["size"]],
        }
        if set(variants["size"]) - set(options["sizes"]):
            raise ValueError("Catalog contains sizes outside XS-XL")
        if set(options["categories"]) - {"Trousers", "T-shirt", "Dress"}:
            raise ValueError("Catalog contains categories outside the shared contract")
        # Exclusive creation: never replace an existing snapshot or source data.
        with args.out.open("x", encoding="utf-8") as output:
            output.write(json.dumps(options, ensure_ascii=False, indent=2) + "\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Vocabulary export failed: {error}\n")
    print(f"Exported vocabulary: {len(options['colors'])} colors; no product records or images")


if __name__ == "__main__":
    main()
