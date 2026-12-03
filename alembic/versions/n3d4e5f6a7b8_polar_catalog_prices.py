"""Align the public subscription catalog with the Polar product prices."""

import sqlalchemy as sa
from alembic import op


revision = "n3d4e5f6a7b8"
down_revision = "m0a1b2c3d4e5"
branch_labels = None
depends_on = None


OLD_AND_NEW = (
    ("weekly", 14.99, 12.99),
    ("monthly", 35.99, 29.99),
    ("three_months", 79.99, 64.99),
)


def upgrade() -> None:
    statement = sa.text("UPDATE pricing_plans SET price = :price WHERE slug = :slug")
    for slug, _, price in OLD_AND_NEW:
        op.execute(statement.bindparams(slug=slug, price=price))


def downgrade() -> None:
    statement = sa.text(
        "UPDATE pricing_plans SET price = :old_price WHERE slug = :slug AND price = :price"
    )
    for slug, old_price, price in OLD_AND_NEW:
        op.execute(statement.bindparams(slug=slug, old_price=old_price, price=price))
