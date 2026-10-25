"""Edge-case tests on small made-up fixtures (no H&M rows). Run:

    python test_catalog.py
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prepare_catalog as pc  # noqa: E402
import validate_catalog as vc  # noqa: E402

CFG = json.loads((HERE / "catalog_config.json").read_text(encoding="utf-8"))
HEADER = list(pc.FIELDS)


def make_raw(root: Path, rows: list[tuple], images: dict[str, str]) -> Path:
    """rows: (article_id, product_code, name, type, group, colour, desc).
    images: article_id -> 'ok' | 'corrupt' (absent = missing)."""
    with (root / "articles.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)
    for aid, kind in images.items():
        p = root / pc.image_rel(aid)
        p.parent.mkdir(parents=True, exist_ok=True)
        if kind == "ok":
            Image.new("RGB", (4, 4), "navy").save(p, "JPEG")
        else:
            p.write_bytes(b"not a jpeg")
    return root


class LabelRule(unittest.TestCase):
    def v(self, cat: str, desc: str) -> str:
        return pc.label_verdict(cat, desc, CFG)[0]

    def test_own_garment(self):
        self.assertEqual(self.v("Trousers", "Relaxed-fit joggers in stretch cotton twill."), "own")

    def test_other_garment_mentioned_later_is_kept(self):
        self.assertEqual(self.v("Trousers", "Trousers in twill. Wear with a matching jacket."), "own")

    def test_opens_as_other_garment_after_adjectives(self):
        self.assertEqual(self.v("Trousers", "Short, sleeveless jumpsuit in woven fabric."), "other")

    def test_marketing_label_is_skipped(self):
        self.assertEqual(self.v("Trousers", "STUDIO COLLECTION. Jeans in denim."), "own")
        self.assertEqual(self.v("Trousers", "Shaping. 5-pocket jeans in denim."), "own")

    def test_garment_word_is_never_treated_as_label(self):
        self.assertEqual(self.v("Dress", "Jeans. Something else."), "other")

    def test_tunic_is_ambiguous_and_unknown_is_unknown(self):
        self.assertEqual(self.v("Dress", "Tunic in viscose."), "ambiguous")
        self.assertEqual(self.v("Trousers", "Legs in soft fabric."), "unknown")


class Pools(unittest.TestCase):
    def build(self, rows, images):
        tmp = Path(tempfile.mkdtemp())
        return pc.build_pools(make_raw(tmp, rows, images), CFG)

    def test_leading_zeros_and_same_colour_fallback(self):
        rows = [
            ("0000001001", "0000001", "A", "Trousers", "Menswear", "Black", "Trousers in twill."),
            ("0000001002", "0000001", "A", "Trousers", "Menswear", "Black", "Trousers in twill."),
            ("0000001003", "0000001", "A", "Trousers", "Menswear", "Black", "Trousers in twill."),
        ]
        pools = self.build(rows, {"0000001001": "corrupt", "0000001002": "ok", "0000001003": "ok"})
        p = pools.products["0000001"]
        self.assertEqual(p["colours"]["Black"].article_id, "0000001002")
        reasons = {(e.article_id, e.reason) for e in pools.exclusions}
        self.assertIn(("0000001001", "corrupt_image"), reasons)
        self.assertIn(("0000001003", "same_colour_collapsed"), reasons)

    def test_missing_image_drops_article_not_product(self):
        rows = [
            ("0000002001", "0000002", "B", "Dress", "Ladieswear", "Red", "Short dress in jersey."),
            ("0000002002", "0000002", "B", "Dress", "Ladieswear", "Blue", "Short dress in jersey."),
        ]
        pools = self.build(rows, {"0000002002": "ok"})
        self.assertEqual(list(pools.products["0000002"]["colours"]), ["Blue"])

    def test_conflicting_category_excludes_product(self):
        rows = [
            ("0000003001", "0000003", "C", "Trousers", "Ladieswear", "Black", "Trousers in twill."),
            ("0000003002", "0000003", "C", "Shorts", "Ladieswear", "Black", "Trousers in twill."),
        ]
        pools = self.build(rows, {"0000003001": "ok", "0000003002": "ok"})
        self.assertNotIn("0000003", pools.products)
        self.assertIn("metadata_conflict", {e.reason for e in pools.exclusions})


class Quotas(unittest.TestCase):
    def test_largest_remainder_and_mandatory(self):
        order = ["Ladieswear", "Menswear", "Divided"]
        q, _ = pc.quotas({"Ladieswear": 1, "Menswear": 1, "Divided": 1}, 200, order, Counter())
        self.assertEqual(q, {"Ladieswear": 67, "Menswear": 67, "Divided": 66})
        q, notes = pc.quotas({"Ladieswear": 999, "Menswear": 1, "Divided": 0}, 10, order, Counter({"Menswear": 1}))
        self.assertEqual(sum(q.values()), 10)
        self.assertGreaterEqual(q["Menswear"], 1)


class DemoCollision(unittest.TestCase):
    def test_validator_flags_cheap_dark_blue_trousers_at_sel03(self):
        root = Path(tempfile.mkdtemp())
        pc.write_csv(root / "sellers.csv", CFG["sellers"], vc.COLUMNS["sellers.csv"])
        pc.write_csv(root / "products.csv", [
            {"product_id": "prd_0000004", "prod_name": "D", "category": "Trousers", "index_group": "Menswear",
             "detail_desc": "Trousers in twill.", "seller_id": "sel_03", "image_path": "images/000/0000004001.jpg"},
        ], vc.COLUMNS["products.csv"])
        pc.write_csv(root / "variants.csv", [
            {"variant_id": "var_0000004001_M", "article_id": "0000004001", "product_id": "prd_0000004",
             "color": "Dark Blue", "size": "M", "price": 3000, "stock": 5, "image_path": "images/000/0000004001.jpg"},
        ], vc.COLUMNS["variants.csv"])
        pc.write_csv(root / "exclusions.csv", [], vc.COLUMNS["exclusions.csv"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = vc.validate(root, CFG, check_images=False)
        self.assertFalse(ok)
        self.assertIn("sel_03 has no other Dark Blue M trousers", out.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=1)
