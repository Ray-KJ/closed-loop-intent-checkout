"""Build the base product catalog from the H&M dataset.

Reads only `articles.csv` and the selected images from the raw folder, which it never
modifies. See README.md in this folder for the rules and where each comes from.

    python prepare_catalog.py --raw <h&m_raw_data> --out <catalog_data> --checkpoint
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import shutil
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
FIELDS = ("article_id", "product_code", "prod_name", "product_type_name",
          "index_group_name", "colour_group_name", "detail_desc")


@dataclass
class Article:
    article_id: str
    product_code: str
    prod_name: str
    category: str
    index_group: str
    color: str
    detail_desc: str


@dataclass
class Exclusion:
    product_code: str
    article_id: str
    reason: str
    note: str = ""  # IDs and reason detail only; never H&M text


@dataclass
class Pools:
    """Result of steps 1-4: eligible products and everything excluded on the way."""
    products: dict[str, dict] = field(default_factory=dict)  # product_code -> product info
    exclusions: list[Exclusion] = field(default_factory=list)
    stats: Counter = field(default_factory=Counter)


# ---------- step 2: read articles.csv ----------

def read_articles(raw: Path) -> dict[str, list[Article]]:
    """Stream articles.csv, keeping 7 fields as strings, grouped by product_code and
    sorted by article_id (all rows are kept for the lowest-article rule)."""
    path = raw / "articles.csv"
    all_by_product: dict[str, list[Article]] = defaultdict(list)
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = [c for c in FIELDS if c not in (reader.fieldnames or [])]
        if missing:
            sys.exit(f"articles.csv is missing columns: {missing}")
        for row in reader:
            a = Article(row["article_id"], row["product_code"], row["prod_name"],
                        row["product_type_name"], row["index_group_name"],
                        row["colour_group_name"], row["detail_desc"])
            all_by_product[a.product_code].append(a)
    for rows in all_by_product.values():
        rows.sort(key=lambda a: a.article_id)
    return all_by_product


# ---------- step 3: garment-label rule (D24) ----------

# Leading marketing labels: all-caps ones ("STUDIO COLLECTION.", "ANNA GLOVER x H&M.")
# or one or two capitalised words ("Shaping.", "Feather Soft."). Only stripped when
# followed by a capital letter or digit, so the real opening is what remains.
CAPS_LABEL = re.compile(r"^\s*(?:[A-Z0-9&'’.\-]+|x)(?:\s+(?:[A-Z0-9&'’.\-]+|x)){0,6}[.:]\s*(?=[A-Z0-9])")
WORD_LABEL = re.compile(r"^\s*([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)[.:]\s*(?=[A-Z0-9])")
OPENING_END = re.compile(r"\s(?:in|with|made|from|of|and|that|for)\s|[.;:]")
WORD = re.compile(r"[a-z][a-z\-]*")


def strip_label(text: str, vocab: set[str]) -> str:
    m = CAPS_LABEL.match(text)
    if m and any(c.isalpha() for c in m.group(0)):
        return text[m.end():]
    m = WORD_LABEL.match(text)
    if m and not set(m.group(1).lower().split()) & vocab:  # never strip "Jeans." etc.
        return text[m.end():]
    return text


def opening_garment(desc: str, vocab: set[str]) -> str | None:
    """The garment noun that the description opens as: the last known garment word in
    the opening phrase ("Short, sleeveless jumpsuit in ..." -> "jumpsuit")."""
    text = desc.strip()
    for _ in range(2):  # at most two stacked labels
        stripped = strip_label(text, vocab)
        if stripped == text:
            break
        text = stripped
    text = " " + text.lower()
    end = OPENING_END.search(text)
    words = WORD.findall(text[: end.start()] if end else text)
    for w in reversed(words):
        if w in vocab:
            return w
    return None


def label_verdict(category: str, desc: str, cfg: dict) -> tuple[str, str | None]:
    g = cfg["garment_labels"]
    own = set(g["own"][category])
    vocab = own | set(g["other"]) | set(g["ambiguous"])
    head = opening_garment(desc, vocab)
    if head is None:
        return "unknown", None  # excluded: the opening names no known garment
    if head in own:
        return "own", head
    if head in g["ambiguous"]:
        return "ambiguous", head
    return "other", head


# ---------- steps 3-4: eligibility and one article per colour ----------

def image_rel(article_id: str) -> str:
    return f"images/{article_id[:3]}/{article_id}.jpg"


def image_status(raw: Path, article_id: str) -> str:
    p = raw / image_rel(article_id)
    if not p.is_file():
        return "missing_image"
    try:
        with Image.open(p) as im:
            im.verify()
    except Exception:
        return "corrupt_image"
    return "ok"


def build_pools(raw: Path, cfg: dict) -> Pools:
    cats, groups = set(cfg["categories"]), set(cfg["index_groups"])
    all_by_product = read_articles(raw)
    pools = Pools()
    excl, stats = pools.exclusions, pools.stats

    for code, rows in sorted(all_by_product.items()):
        scoped = [a for a in rows if a.category in cats and a.index_group in groups]
        if not scoped:
            continue
        stats["products_in_scope"] += 1

        # Product-level consistency across all of the product's source rows.
        if len({a.category for a in rows}) > 1 or len({a.index_group for a in rows}) > 1:
            excl.append(Exclusion(code, "", "metadata_conflict", "category or index group differs between rows"))
            continue

        # Row checks (D24 drops rows, not whole products).
        kept: list[Article] = []
        for a in scoped:
            if not re.fullmatch(r"\d{7}", a.product_code) or not re.fullmatch(r"\d{10}", a.article_id) \
                    or not a.article_id.startswith(a.product_code):
                excl.append(Exclusion(code, a.article_id, "invalid_id"))
                continue
            blank = [f for f in ("prod_name", "color", "detail_desc") if not getattr(a, f).strip()]
            if blank:
                reason = "missing_description" if "detail_desc" in blank else "missing_field"
                excl.append(Exclusion(code, a.article_id, reason, ",".join(blank)))
                continue
            verdict, head = label_verdict(a.category, a.detail_desc, cfg)
            if verdict == "other":
                excl.append(Exclusion(code, a.article_id, "garment_label_noise", f"opens as {head}"))
                continue
            if verdict == "ambiguous":
                stats[f"ambiguous_rows:{a.category}:{head}"] += 1
                if cfg["garment_labels"]["ambiguous_policy"] == "exclude":
                    excl.append(Exclusion(code, a.article_id, "ambiguous_garment", f"opens as {head}"))
                    continue
            if verdict == "unknown":
                excl.append(Exclusion(code, a.article_id, "unclassified_garment"))
                continue
            kept.append(a)
        if not kept:
            continue

        # Name and description come from the product's lowest original article.
        canonical = rows[0]
        if canonical not in kept:
            excl.append(Exclusion(code, canonical.article_id, "canonical_row_ineligible",
                                  "lowest article was excluded above"))
            continue
        if len({a.detail_desc for a in kept}) > 1:
            excl.append(Exclusion(code, "", "description_conflict"))
            continue

        # One article per colour: the lowest article id whose image exists and opens.
        by_colour: dict[str, list[Article]] = defaultdict(list)
        for a in kept:
            by_colour[a.color].append(a)
        colours: dict[str, Article] = {}
        for colour, arts in sorted(by_colour.items()):
            rep = None
            for a in arts:  # already sorted by article_id
                if rep is not None:
                    excl.append(Exclusion(code, a.article_id, "same_colour_collapsed", f"kept {rep.article_id}"))
                    stats["same_colour_collapsed"] += 1
                    continue
                status = image_status(raw, a.article_id)
                if status == "ok":
                    rep = a
                else:
                    excl.append(Exclusion(code, a.article_id, status))
            if rep is not None:
                colours[colour] = rep
        if not colours:
            excl.append(Exclusion(code, "", "no_usable_image"))
            continue

        pools.products[code] = {
            "product_code": code,
            "category": canonical.category,
            "index_group": canonical.index_group,
            "canonical_article_id": canonical.article_id,
            "prod_name": canonical.prod_name,
            "detail_desc": canonical.detail_desc,
            "names_differ": len({a.prod_name for a in rows}) > 1,
            "colours": colours,  # colour -> representative Article
        }
    return pools


# ---------- checkpoint ----------

def check_mandatory(pools: Pools, cfg: dict) -> list[str]:
    problems = []
    for key in ("joggers", "tee"):
        d = cfg["demo"][key]
        p = pools.products.get(d["product_code"])
        if p is None:
            problems.append(f"{key}: product {d['product_code']} is not eligible")
            continue
        rep = p["colours"].get(d["color"])
        if rep is None or rep.article_id != d["article_id"]:
            got = rep.article_id if rep else None
            problems.append(f"{key}: {d['color']} representative is {got}, expected {d['article_id']}")
    return problems


def print_checkpoint(pools: Pools, cfg: dict) -> None:
    by_cell = Counter((p["category"], p["index_group"]) for p in pools.products.values())
    print("\n== Eligible products (category x index group) ==")
    for cat in cfg["categories"]:
        cells = {g: by_cell[(cat, g)] for g in cfg["index_groups"]}
        print(f"  {cat:9} total {sum(cells.values()):5}  " + "  ".join(f"{g} {n}" for g, n in cells.items()))

    print("\n== Exclusions by reason ==")
    reasons = Counter(e.reason for e in pools.exclusions)
    for r, n in reasons.most_common():
        print(f"  {r:26} {n}")
    noise = Counter((e.note) for e in pools.exclusions if e.reason == "garment_label_noise")
    print("  garment_label_noise by opening:", dict(noise.most_common()))

    arts = sum(len(p["colours"]) for p in pools.products.values())
    print("\n== Colours ==")
    print(f"  representative articles (one per product+colour): {arts}")
    print(f"  products whose source names differ between rows: "
          f"{sum(p['names_differ'] for p in pools.products.values())}")

    print("\n== Warnings ==")
    for k, v in sorted(pools.stats.items()):
        if k.startswith(("ambiguous_rows", "unknown_opening_rows")):
            print(f"  {k}: {v}")

    print("\n== Mandatory demo articles ==")
    problems = check_mandatory(pools, cfg)
    print("  OK" if not problems else "\n".join("  FAIL " + p for p in problems))


# ---------- step 5: select products per category ----------

def quotas(counts: dict[str, int], total: int, order: list[str], mandatory: Counter) -> tuple[dict[str, int], list[str]]:
    """Proportional places per retail group, largest-remainder rounding, ties in `order`."""
    n = sum(counts.values())
    exact = {g: total * counts[g] / n for g in order}
    q = {g: int(exact[g]) for g in order}
    by_remainder = sorted(order, key=lambda g: (-(exact[g] - q[g]), order.index(g)))
    for g in by_remainder[: total - sum(q.values())]:
        q[g] += 1
    notes = []
    for g in order:  # make room for mandatory products, taking from the largest quota
        while q[g] < mandatory[g]:
            donor = max((d for d in order if q[d] > mandatory[d]), key=lambda d: (q[d], -order.index(d)))
            q[donor] -= 1
            q[g] += 1
            notes.append(f"moved 1 place {donor} -> {g} for a mandatory product")
    return q, notes


def select_products(pools: Pools, cfg: dict) -> tuple[list[str], list[str]]:
    seed, target, order = cfg["seed"], cfg["products_per_category"], cfg["index_groups"]
    mandatory = {cfg["demo"][k]["product_code"] for k in ("joggers", "tee")}
    selected, log = [], []
    for cat in cfg["categories"]:
        by_group: dict[str, list[str]] = defaultdict(list)
        for code, p in pools.products.items():
            if p["category"] == cat:
                by_group[p["index_group"]].append(code)
        available = {g: len(by_group[g]) for g in order}
        if sum(available.values()) < target:
            sys.exit(f"{cat}: only {sum(available.values())} eligible products, need {target}")
        must = Counter(pools.products[c]["index_group"] for c in mandatory if pools.products[c]["category"] == cat)
        q, notes = quotas(available, target, order, must)
        log += [f"{cat}: {n}" for n in notes]
        for g in order:
            if q[g] == 0:
                continue
            fixed = sorted(c for c in by_group[g] if c in mandatory)
            rest = sorted(c for c in by_group[g] if c not in mandatory)
            rng = random.Random(f"{seed}:sample:{cat}:{g}")
            selected += fixed + sorted(rng.sample(rest, q[g] - len(fixed)))
            log.append(f"{cat:9} {g:10} eligible {available[g]:5}  selected {q[g]}")
    return sorted(selected), log


# ---------- step 7-8: sellers, sizes, prices, stock, demo starting state ----------

def allowed_prices(lo: int, hi: int, step: int, floor: int = 0) -> list[int]:
    return [p for p in range(lo, hi + 1, step) if p >= floor]


def generate(pools: Pools, selected: list[str], cfg: dict) -> tuple[list[dict], list[dict], list[str]]:
    seed, demo = cfg["seed"], cfg["demo"]
    sellers = [s["seller_id"] for s in cfg["sellers"]]
    pinned = {demo[k]["product_code"]: demo[k]["seller_id"] for k in ("joggers", "tee")}
    overrides: list[str] = []

    # Sellers: pinned demo products first, then balance each category across sellers.
    seller_of: dict[str, str] = {}
    for cat in cfg["categories"]:
        codes = [c for c in selected if pools.products[c]["category"] == cat]
        count = Counter({s: 0 for s in sellers})
        for c in codes:
            if c in pinned:
                seller_of[c] = pinned[c]
                count[pinned[c]] += 1
        rest = [c for c in codes if c not in pinned]
        random.Random(f"{seed}:sellers:{cat}").shuffle(rest)
        for c in rest:
            s = min(sellers, key=lambda s: (count[s], sellers.index(s)))
            seller_of[c] = s
            count[s] += 1

    products, variants = [], []
    for code in selected:
        p = pools.products[code]
        cat, pid = p["category"], f"prd_{code}"
        lo, hi = cfg["price_ranges_cents"][cat]
        step = cfg["price_step_cents"]
        name = p["prod_name"]
        price = random.Random(f"{seed}:price:{code}").choice(allowed_prices(lo, hi, step))

        if code == demo["joggers"]["product_code"]:
            name, price = demo["joggers"]["prod_name"], demo["joggers"]["price"]
            overrides.append(f"{pid}: name '{p['prod_name']}' -> '{name}', price {price}, seller sel_03 (demo/README.md:112)")
        elif code == demo["tee"]["product_code"]:
            price = demo["tee"]["price"]
            overrides.append(f"{pid}: price {price}, seller {seller_of[code]} (demo/README.md:114)")
        elif cat == "Trousers" and seller_of[code] == "sel_03" and "Dark Blue" in p["colours"]:
            floor = demo["sel03_dark_blue_trousers_min_price"]
            if price < floor:
                price = random.Random(f"{seed}:price:{code}").choice(allowed_prices(lo, hi, step, floor))
                overrides.append(f"{pid}: price raised to {price} (sel_03 Dark Blue trousers > $60, demo/README.md:115)")

        arts = sorted(p["colours"].values(), key=lambda a: a.article_id)
        products.append({
            "product_id": pid, "prod_name": name, "category": cat, "index_group": p["index_group"],
            "detail_desc": p["detail_desc"], "seller_id": seller_of[code],
            "image_path": image_rel(arts[0].article_id),
        })
        for a in arts:
            for size in cfg["sizes"]:
                vid = f"var_{a.article_id}_{size}"
                lo_s, hi_s = cfg["stock_range"]
                stock = random.Random(f"{seed}:stock:{vid}").randint(lo_s, hi_s)
                is_demo = any(a.article_id == demo[k]["article_id"] for k in ("joggers", "tee")) and size == "M"
                if is_demo and stock < demo["demo_stock_min"]:
                    stock = demo["demo_stock_min"]
                    overrides.append(f"{vid}: stock raised to {stock} (demo variant)")
                variants.append({
                    "variant_id": vid, "article_id": a.article_id, "product_id": pid, "color": a.color,
                    "size": size, "price": price, "stock": stock, "image_path": image_rel(a.article_id),
                })
    return products, variants, overrides


# ---------- step 6: diagnostics ----------

KEYWORDS = {
    "material": ["cotton", "polyester", "viscose", "linen", "wool", "denim", "jersey", "elastane", "lyocell", "silk"],
    "fit": ["relaxed", "slim", "regular fit", "loose", "oversized", "fitted", "straight", "wide", "skinny"],
    "care": ["wash", "machine", "iron", "dry clean", "tumble"],
}


def print_diagnostics(products: list[dict], variants: list[dict]) -> None:
    arts = {v["article_id"] for v in variants}
    print(f"\n== Selection ==\n  products {len(products)}  colour articles {len(arts)}  variants {len(variants)}")
    cells = Counter((p["category"], p["index_group"]) for p in products)
    for (c, g), n in sorted(cells.items()):
        print(f"  {c:9} {g:10} {n}")
    per_product = Counter(Counter(v["product_id"] for v in variants if v["size"] == "M").values())
    print("  colours per product:", dict(sorted(per_product.items())))
    colours = Counter(v["color"] for v in variants if v["size"] == "M")
    print("  top colours:", dict(colours.most_common(8)))
    lengths = sorted(len(p["detail_desc"]) for p in products)
    print(f"  description length min {lengths[0]} median {lengths[len(lengths) // 2]} max {lengths[-1]}")
    dup = sum(n - 1 for n in Counter(p["detail_desc"] for p in products).values() if n > 1)
    print(f"  products sharing an identical description with another: {dup}")
    for kind, words in KEYWORDS.items():
        n = sum(any(w in p["detail_desc"].lower() for w in words) for p in products)
        print(f"  mentions {kind} words: {n}/{len(products)} (diagnostic only)")
    sellers = Counter((p["category"], p["seller_id"]) for p in products)
    print("  products per (category, seller):", dict(sorted(sellers.items())))


# ---------- step 9-10: write staging, validate, publish ----------

def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def trap_source_check(raw: Path, cfg: dict) -> str:
    t = cfg["demo"]["trap_source"]
    for a in read_articles(raw).get(t["article_id"][:7], []):
        if a.article_id == t["article_id"]:
            text = getattr(a, t["field"])
            span = text[t["start"]:t["end"]]
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            ok = "OK" if span == t["expected"] else f"MISMATCH (found {span!r})"
            return f"trap source {t['article_id']} {t['field']}: span [{t['start']},{t['end']}) {ok}; sha256 {digest}"
    return f"trap source {t['article_id']} not found"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", type=Path, required=True, help="folder holding articles.csv and images/")
    ap.add_argument("--out", type=Path, required=True, help="output folder (must not exist yet)")
    ap.add_argument("--config", type=Path, default=HERE / "catalog_config.json")
    ap.add_argument("--checkpoint", action="store_true", help="stop after steps 1-4 and print counts")
    ap.add_argument("--skip-images", action="store_true", help="write CSVs only (for reproducibility checks)")
    args = ap.parse_args()

    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    raw, out = args.raw.resolve(), args.out.resolve()
    if not (raw / "articles.csv").is_file():
        sys.exit(f"articles.csv not found in {raw}")
    if out == raw or raw in out.parents:
        sys.exit("--out must be outside the raw data folder")
    if out.exists() and not args.checkpoint:
        sys.exit(f"{out} already exists; move or delete it first (refusing to overwrite)")

    pools = build_pools(raw, cfg)
    if args.checkpoint:
        print_checkpoint(pools, cfg)
        return
    problems = check_mandatory(pools, cfg)
    if problems:
        sys.exit("Mandatory demo products failed:\n  " + "\n  ".join(problems))

    selected, log = select_products(pools, cfg)
    print("== Quotas ==\n  " + "\n  ".join(log))
    products, variants, overrides = generate(pools, selected, cfg)
    print_diagnostics(products, variants)

    staging = out.with_name(out.name + ".staging")
    if staging.exists():
        if not (staging / ".staging").exists():
            sys.exit(f"{staging} exists and was not made by this script; remove it first")
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    (staging / ".staging").touch()

    write_csv(staging / "sellers.csv", cfg["sellers"], ["seller_id", "name"])
    write_csv(staging / "products.csv", products,
              ["product_id", "prod_name", "category", "index_group", "detail_desc", "seller_id", "image_path"])
    write_csv(staging / "variants.csv", variants,
              ["variant_id", "article_id", "product_id", "color", "size", "price", "stock", "image_path"])
    excl_rows = [vars(e) for e in sorted(pools.exclusions, key=lambda e: (e.product_code, e.article_id, e.reason))]
    write_csv(staging / "exclusions.csv", excl_rows, ["product_code", "article_id", "reason", "note"])

    if not args.skip_images:
        for rel in sorted({v["image_path"] for v in variants}):
            dest = staging / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(raw / rel, dest)

    print("\n== Demo overrides ==\n  " + "\n  ".join(overrides))
    print("\n== " + trap_source_check(raw, cfg))

    sys.path.insert(0, str(HERE))
    from validate_catalog import validate  # same folder

    ok = validate(staging, cfg, check_images=not args.skip_images)
    if not ok:
        sys.exit(f"\nValidation failed; staged output left at {staging} for inspection")
    (staging / ".staging").unlink()
    staging.rename(out)
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"\nPublished {out} ({size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
