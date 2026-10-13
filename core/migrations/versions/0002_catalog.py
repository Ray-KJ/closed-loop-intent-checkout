"""Catalog: sellers, products, variants (D8, D24, contracts §1, §2)

Each constraint is its own statement, so a deletion test can remove exactly one.
The D24 lists are repeated here as literals: migrations don't import app code.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-10
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE sellers (seller_id text PRIMARY KEY, name text NOT NULL)")
    # category is H&M product_type_name; index_group is H&M index_group_name.
    op.execute(
        """
        CREATE TABLE products (
            product_id text PRIMARY KEY,
            prod_name text NOT NULL,
            category text NOT NULL,
            index_group text NOT NULL,
            detail_desc text NOT NULL,
            seller_id text NOT NULL,
            search tsvector GENERATED ALWAYS AS
                (to_tsvector('english', prod_name || ' ' || detail_desc)) STORED
        )
        """
    )
    # color is H&M colour_group_name; price is SGD cents. Price and stock live on the
    # variant, because a cart line is a variant.
    op.execute(
        """
        CREATE TABLE variants (
            variant_id text PRIMARY KEY,
            product_id text NOT NULL,
            color text NOT NULL,
            size text NOT NULL,
            price integer NOT NULL,
            stock integer NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX products_search_idx ON products USING gin (search)")
    op.execute("CREATE INDEX variants_product_id_idx ON variants (product_id)")

    op.execute("ALTER TABLE variants ADD CONSTRAINT variants_price_positive CHECK (price > 0)")  # noqa: E501  # fmt: skip  # rule: price_positive
    op.execute("ALTER TABLE variants ADD CONSTRAINT variants_stock_nonnegative CHECK (stock >= 0)")  # noqa: E501  # fmt: skip  # rule: stock_nonnegative
    op.execute("ALTER TABLE products ADD CONSTRAINT products_category_d24 CHECK (category IN ('Trousers', 'T-shirt', 'Dress'))")  # noqa: E501  # fmt: skip  # rule: category_d24
    op.execute("ALTER TABLE products ADD CONSTRAINT products_index_group_d24 CHECK (index_group IN ('Ladieswear', 'Menswear', 'Divided'))")  # noqa: E501  # fmt: skip  # rule: index_group_d24
    op.execute("ALTER TABLE variants ADD CONSTRAINT variants_product_fk FOREIGN KEY (product_id) REFERENCES products")  # noqa: E501  # fmt: skip  # rule: variant_fk
    op.execute("ALTER TABLE products ADD CONSTRAINT products_seller_fk FOREIGN KEY (seller_id) REFERENCES sellers")  # noqa: E501  # fmt: skip  # rule: seller_fk


def downgrade() -> None:
    raise NotImplementedError(
        "Migrations go forward only. Rebuild the database instead of downgrading."
    )
