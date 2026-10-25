# H&M Base Catalog

**`prepare_catalog.py` is the main data-preparation script.** It reads your local H&M
raw data, cleans and samples products, adds marketplace fields, copies selected
images, and validates the output.

The catalog contains **600 real products: 200 Trousers, 200 T-shirt and 200 Dress**.
It includes the required real demo products and their initial values. Synthetic
traps and runtime demo actions are not included.

Download raw data from: https://www.kaggle.com/competitions/h-and-m-personalized-fashion-recommendations/data

In case you cannot download raw data, this is the filtered catalog_data.zip: https://nusu-my.sharepoint.com/:u:/g/personal/e1553802_u_nus_edu/IQDplwk9FQMURqky_L6XQmc-AVF5MlOvlyVS1d7V0dM8Ht0?e=GGfSO2

## Alignment with D18

[D18 — Dataset: H&M with a generated layer](../../docs/decisions.md) states:

> The data is never committed; `data/scripts/` downloads it.

This workflow follows D18's H&M-plus-generated-fields design and keeps raw data,
prepared CSVs and images out of Git. The download step currently remains manual:
obtain the dataset from Kaggle, then run `prepare_catalog.py` with `--raw` pointing
to the extracted folder. Automatic downloading under `data/scripts/` is not yet
implemented.

## Quick start

You need Python 3.13, Pillow, and the extracted H&M dataset. Only `articles.csv` and
`images/` are used; the raw files are never modified.

From the repository root on macOS/Linux:

```sh
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install pillow
cd data/scripts

python prepare_catalog.py --raw "../../../h&m_raw_data" --out "../../../catalog_data"
```

On Windows PowerShell, create the environment with `py -3.13 -m venv .venv` and
activate it with `.\.venv\Scripts\Activate.ps1`, then follow the remaining commands.

- `--raw`: folder directly containing `articles.csv` and `images/`. It can be anywhere;
  replace the example with your own quoted path.
- `--out`: new output folder. An existing folder is not overwritten.
- Settings come from `catalog_config.json` automatically.

The script builds in a staging folder and publishes the output only after validation.
Use a new output name when rebuilding so your existing catalog stays intact.

## Files in this folder

| File | Purpose |
|---|---|
| `prepare_catalog.py` | **Main script:** builds the catalog |
| `catalog_config.json` | Required settings: seed, filters, sellers, price/stock ranges and demo values |
| `validate_catalog.py` | Required validation module; also runs independently |
| `test_catalog.py` | Optional synthetic tests for the scripts |
| `README.md` | Instructions and data mapping |

Keep these five files in Git. Keep raw data, generated CSVs/images, `.venv/` and
`__pycache__/` out of Git.

## Output

| File | Columns / contents |
|---|---|
| `products.csv` | `product_id, prod_name, category, index_group, detail_desc, seller_id, image_path` |
| `variants.csv` | `variant_id, article_id, product_id, color, size, price, stock, image_path` |
| `sellers.csv` | `seller_id, name` |
| `exclusions.csv` | Excluded/collapsed source IDs, reasons and short notes |
| `images/` | Selected original images, organized by article ID prefix |

CSVs use UTF-8. **Read IDs as strings** to preserve leading zeros. Prices are integer
SGD cents (`4999` = SGD 49.99). Image paths are relative to the output folder.

## Preparation rules

- Keep Trousers, T-shirt and Dress in Ladieswear, Menswear and Divided. Divided is a
  source retail group, not a seller or gender label.
- Exclude missing required data, conflicting product metadata and descriptions whose
  opening garment fails the configured checks. Ambiguous/unclassified openings are
  excluded by the current preparation policy.
- Keep one article per product/color: the lowest eligible article ID whose image
  passes the image check. Products without usable images are excluded.
- Select 200 products per category, proportionally across eligible retail groups,
  using seed `5007`. Required demo products are always included.
- Product name and description use the lowest original article ID, except the explicit
  demo joggers name override. Accepted descriptions are preserved unchanged.

| Output field | Source / rule |
|---|---|
| `product_id` | `prd_<product_code>` |
| `variant_id` | `var_<article_id>_<size>` |
| `category` / `index_group` / `color` | `product_type_name` / `index_group_name` / `colour_group_name` |
| Sizes | XS, S, M, L, XL for each retained article |
| Sellers | Three synthetic sellers; one per product; all categories at every seller |
| Ordinary prices | Trousers 2999–7999, T-shirt 1999–3999, Dress 2499–8999 cents; 100-cent increments; one price per product |
| Stock | Synthetic integer 0–30 per variant |
| Images | Original article image; shared across its sizes; product preview uses the lowest retained article |

The real demo joggers use `var_0525500003_M`, name `Mike jogger`, seller `sel_03`,
and price 4999 cents. The Black tee uses `var_0386859006_M`, seller `sel_01`, and
price 1499 cents. Both have positive stock. Other Dark Blue trousers at `sel_03`
are priced above 6000 cents, and ordinary tees above 1500 cents, to preserve the
specified initial demo conditions. These are synthetic starting values, not real
H&M prices or inventory.

Reference: [data requirements](../../docs/product-data-requirements.md),
[contracts](../../docs/contracts.md), [decisions](../../docs/decisions.md), and
[demo seed data](../../demo/README.md). Exact sampling, color consolidation and
ordinary price ranges are preparation choices within those requirements.

## Check or reproduce the catalog

Run from `data/scripts/`:

```sh
# Check an existing catalog, including full image decoding
python validate_catalog.py --catalog "../../../catalog_data"

# Run the synthetic tests
python test_catalog.py

# Rebuild CSVs separately for comparison; leaves the original catalog untouched
python prepare_catalog.py --raw "../../../h&m_raw_data" --out "../../../catalog_csv_check" --skip-images
```

`--skip-images` still checks candidate raw images, but skips copying images and final
image validation. Its output is for comparison, not a complete catalog delivery.

**Verified on 25 October 2026:** all four CSVs reproduced byte-for-byte against the
local catalog. All 1,210 copied images matched the raw originals. The delivery has
600 products, 6,050 variants and about 324 MB of images; the extracted ZIP passed
all 44 checks, and all 11 synthetic tests passed.

Use the same raw data, image availability, scripts, configuration and Python
environment to reproduce the build. Partial raw images or changed settings can
change the result. This verifies the prepared files, not Core integration.
