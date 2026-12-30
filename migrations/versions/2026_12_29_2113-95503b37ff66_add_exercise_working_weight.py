"""add exercise working weight

Revision ID: 95503b37ff66
Revises: 60ed997ebd06
Create Date: 2026-12-29 21:13:06.913005

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "95503b37ff66"
down_revision: str | Sequence[str] | None = "60ed997ebd06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("exercises", sa.Column("working_weight_kg", sa.Double(), nullable=True))
    op.create_check_constraint(
        op.f("ck_exercises_working_weight"),
        "exercises",
        "working_weight_kg IS NULL OR working_weight_kg > 0",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("ck_exercises_working_weight"), "exercises", type_="check")
    op.drop_column("exercises", "working_weight_kg")
