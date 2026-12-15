"""PostGIS, for turning a reader's coordinates into a place and measuring distance to catalogs.

Nothing uses it yet. Created here, on its own, so the deployed database has it before any table or
query needs it, and a problem enabling it shows up without other changes riding along.

The downgrade drops it, so a downgrade restores exactly the schema this revision started from. A
database where PostGIS was enabled by hand before this revision loses it on a downgrade; upgrading
again restores it.

Revision ID: b8d4f02a6c31
Revises: a7c3e91f5d20
Create Date: 2026-12-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b8d4f02a6c31"
down_revision: str | None = "a7c3e91f5d20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public")


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS postgis")
