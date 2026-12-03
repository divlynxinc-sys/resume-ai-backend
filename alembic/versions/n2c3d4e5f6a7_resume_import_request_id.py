"""Store import confirmation identity independently of resume content."""

import sqlalchemy as sa
from alembic import op


revision = "n2c3d4e5f6a7"
down_revision = "m0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("resumes", sa.Column("import_request_id", sa.Uuid(), nullable=True))
    op.create_unique_constraint(
        "uq_resumes_user_import_request", "resumes", ["user_id", "import_request_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_resumes_user_import_request", "resumes", type_="unique")
    op.drop_column("resumes", "import_request_id")
