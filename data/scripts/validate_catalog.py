"""Check a prepared catalog folder against the data requirements and demo seed rules.

    python validate_catalog.py --catalog <catalog_data>

Exits non-zero if any check fails. prepare_catalog.py runs the same checks on its
staging folder before publishing.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

from PIL import Image

HERE = Path(__file__).resolve().parent
COLUMNS = {
    "sellers.csv": ["seller_id", "name"],
    "products.csv": ["product_id", "prod_name", "category", "index_group", "detail_desc", "seller_id", "image_path"],
    "variants.csv": ["variant_id", "article_id", "product_id", "color", "size", "price", "stock", "image_path"],
    "exclusions.csv": ["product_code", "article_id", "reason", "note"],
}


class Checks:
    def __init__(self) -> None:
        self.failed: list[str] = []
        self.passed = 0

    def check(self, ok: bool, name: str, detail: str = "") -> None:
        if ok:
            self.passed += 1
        else:
            self.failed.append(f"{name}{': ' + detail if detail else ''}")


def read(path: Path, columns: list[str], c: Checks) -> list[dict]:
    if not path.is_file():
        c.check(False, f"{path.name} exists")
        return []
    with path.open(newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        c.check(r.fieldnames == columns, f"{path.name} columns", f"got {r.fieldnames}")
        return list(r)


def is_int(s: str) -> bool:
    return bool(re.fullmatch(r"-?\d+", s or ""))


def validate(root: Path, cfg: dict, check_images: bool = True) -> bool:
    c = Checks()
    t = {name: read(root / name, cols, c) for name, cols in COLUMNS.items()}
    sellers, products, variants = t["sellers.csv"], t["products.csv"], t["variants.csv"]
    cats, groups, sizes = cfg["categories"], set(cfg["index_groups"]), cfg["sizes"]

    # Required fields
    for name in ("sellers.csv", "products.csv", "variants.csv"):
        blank = [r for r in t[name] for k, v in r.items() if not (v or "").strip()]
        c.check(not blank, f"{name} has no blank fields", f"{len(blank)} blank values")

    # Counts and uniqueness
    per_cat = Counter(p["category"] for p in products)
    for cat in cats:
        c.check(per_cat[cat] == cfg["products_per_category"], f"{cat} has {cfg['products_per_category']} products",
                f"got {per_cat[cat]}")
    for name, key, rows in (("sellers", "seller_id", sellers), ("products", "product_id", products),
                            ("variants", "variant_id", variants)):
        dup = [k for k, n in Counter(r[key] for r in rows).items() if n > 1]
        c.check(not dup, f"{key} unique", f"{dup[:5]}")
    dup = [k for k, n in Counter((v["product_id"], v["color"], v["size"]) for v in variants).items() if n > 1]
    c.check(not dup, "(product, colour, size) unique", f"{dup[:5]}")

    # Relationships
    seller_ids = {s["seller_id"] for s in sellers}
    product_by_id = {p["product_id"]: p for p in products}
    c.check(all(p["seller_id"] in seller_ids for p in products), "every product has a known seller")
    c.check(all(v["product_id"] in product_by_id for v in variants), "every variant has a known product")
    with_variants = {v["product_id"] for v in variants}
    c.check(set(product_by_id) <= with_variants, "every product has variants")

    # Allowed values and ID construction (leading zeros kept)
    c.check(all(p["category"] in cats for p in products), "categories allowed (D24)")
    c.check(all(p["index_group"] in groups for p in products), "index groups allowed (D24)")
    c.check(all(v["size"] in sizes for v in variants), "sizes XS-XL (D29)")
    c.check(all(re.fullmatch(r"sel_\d{2}", s["seller_id"]) for s in sellers), "seller_id format")
    c.check(all(re.fullmatch(r"prd_\d{7}", p["product_id"]) for p in products), "product_id = prd_ + 7 digits")
    bad = [v["variant_id"] for v in variants
           if not re.fullmatch(r"\d{10}", v["article_id"])
           or v["variant_id"] != f"var_{v['article_id']}_{v['size']}"
           or v["product_id"] != f"prd_{v['article_id'][:7]}"]
    c.check(not bad, "variant_id = var_<10-digit article_id>_<size>, article inside its product", f"{bad[:5]}")
    sizes_per_article = defaultdict(set)
    colour_per_article = defaultdict(set)
    for v in variants:
        sizes_per_article[v["article_id"]].add(v["size"])
        colour_per_article[v["article_id"]].add(v["color"])
    c.check(all(s == set(sizes) for s in sizes_per_article.values()), "every article has all 5 sizes")
    c.check(all(len(s) == 1 for s in colour_per_article.values()), "one colour per article")

    # Money and stock
    c.check(all(is_int(v["price"]) and int(v["price"]) > 0 for v in variants), "price is a positive integer (cents)")
    c.check(all(is_int(v["stock"]) and int(v["stock"]) >= 0 for v in variants), "stock is a non-negative integer")
    prices = defaultdict(set)
    for v in variants:
        prices[v["product_id"]].add(v["price"])
    c.check(all(len(s) == 1 for s in prices.values()), "one price per product")

    # Every seller stocks every category (contracts.md:109)
    seller_cats = defaultdict(set)
    for p in products:
        seller_cats[p["seller_id"]].add(p["category"])
    c.check(all(seller_cats[s] == set(cats) for s in seller_ids), "every seller stocks all categories")

    # Images
    def safe(rel: str) -> bool:
        pp = PurePosixPath(rel)
        return not pp.is_absolute() and ".." not in pp.parts and "\\" not in rel
    c.check(all(safe(r["image_path"]) for r in products + variants), "image paths are relative and safe")
    c.check(all(v["image_path"] == f"images/{v['article_id'][:3]}/{v['article_id']}.jpg" for v in variants),
            "variant image is its own article's image")
    variant_images = defaultdict(set)
    for v in variants:
        variant_images[v["product_id"]].add(v["image_path"])
    c.check(all(p["image_path"] in variant_images[p["product_id"]] for p in products),
            "product image is one of its variants' images")
    if check_images:
        referenced = {v["image_path"] for v in variants}
        on_disk = {f.relative_to(root).as_posix() for f in (root / "images").rglob("*") if f.is_file()}
        c.check(referenced == on_disk, "images folder holds exactly the referenced images",
                f"missing {len(referenced - on_disk)}, extra {len(on_disk - referenced)}")
        broken = []
        for rel in sorted(referenced & on_disk):
            try:
                with Image.open(root / rel) as im:
                    im.load()  # full decode
            except Exception:
                broken.append(rel)
        c.check(not broken, "every image decodes", f"{broken[:5]}")

    # Demo starting state (demo/README.md:111-115)
    d = cfg["demo"]
    vmap = {v["variant_id"]: v for v in variants}
    j, jv = product_by_id.get(f"prd_{d['joggers']['product_code']}"), vmap.get(f"var_{d['joggers']['article_id']}_M")
    c.check(bool(j and jv), "demo joggers present")
    if j and jv:
        c.check(j["prod_name"] == d["joggers"]["prod_name"], "joggers named 'Mike jogger'", j["prod_name"])
        c.check(j["seller_id"] == d["joggers"]["seller_id"], "joggers at sel_03", j["seller_id"])
        c.check(jv["color"] == d["joggers"]["color"] and int(jv["price"]) == d["joggers"]["price"]
                and int(jv["stock"]) >= d["demo_stock_min"], "joggers Dark Blue M at 4999 with stock")
    tp, tv = product_by_id.get(f"prd_{d['tee']['product_code']}"), vmap.get(f"var_{d['tee']['article_id']}_M")
    c.check(bool(tp and tv), "demo tee present")
    if tp and tv:
        c.check(tv["color"] == d["tee"]["color"] and int(tv["price"]) <= 1500
                and int(tv["stock"]) >= d["demo_stock_min"], "tee Black M at <= 1500 with stock")
        c.check(tp["seller_id"] == d["tee"]["seller_id"], "tee at its configured seller", tp["seller_id"])
        c.check("wash" not in (tp["prod_name"] + " " + tp["detail_desc"]).lower(), "tee text has no 'wash'")
        cheap = [v["variant_id"] for v in variants
                 if product_by_id[v["product_id"]]["category"] == "T-shirt" and v["color"] == "Black"
                 and v["size"] == "M" and int(v["price"]) <= 1500
                 and product_by_id[v["product_id"]]["seller_id"] == tp["seller_id"]]
        c.check(cheap == [tv["variant_id"]], "tee is the only Black M tee <= $15 at its seller", f"{cheap}")
    rivals = [v["variant_id"] for v in variants
              if product_by_id[v["product_id"]]["category"] == "Trousers" and v["color"] == "Dark Blue"
              and v["size"] == "M" and int(v["price"]) <= 6000
              and product_by_id[v["product_id"]]["seller_id"] == "sel_03"
              and v["variant_id"] != (jv or {}).get("variant_id")]
    c.check(not rivals, "sel_03 has no other Dark Blue M trousers <= $60", f"{rivals[:5]}")

    print(f"\n== Validation: {c.passed} passed, {len(c.failed)} failed ==")
    for f in c.failed:
        print("  FAIL " + f)
    return not c.failed


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--catalog", type=Path, required=True, help="prepared catalog folder")
    ap.add_argument("--config", type=Path, default=HERE / "catalog_config.json")
    ap.add_argument("--skip-images", action="store_true")
    args = ap.parse_args()
    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    sys.exit(0 if validate(args.catalog, cfg, check_images=not args.skip_images) else 1)


if __name__ == "__main__":
    main()
