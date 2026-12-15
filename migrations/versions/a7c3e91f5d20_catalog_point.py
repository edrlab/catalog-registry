"""A catalog can carry a point: the place distance to a reader is measured from.

Two plain columns, WGS84 degrees, nullable: most catalogs have no point. The checks hold what is
always true: both coordinates or neither, each in range (NaN and infinity fall outside), and no
point on a `global` catalog. "A local catalog has a point" is checked with the other document
rules on every write, not here: the code still live while this revision deploys does not know
the columns. A local catalog already stored without a point keeps working; its next save asks for
one.

Adding nullable columns without a default changes only the catalog of the table, and the checks
scan a table of a few rows, so the lock is brief.

Revision ID: a7c3e91f5d20
Revises: 5b7e0c2a9f31
Create Date: 2026-12-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a7c3e91f5d20"
down_revision: str | None = "5b7e0c2a9f31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE catalogs
          ADD COLUMN latitude double precision,
          ADD COLUMN longitude double precision,
          ADD CONSTRAINT ck_catalogs_point_is_a_pair
            CHECK ((latitude IS NULL) = (longitude IS NULL)),
          ADD CONSTRAINT ck_catalogs_latitude_in_range CHECK (latitude BETWEEN -90 AND 90),
          ADD CONSTRAINT ck_catalogs_longitude_in_range CHECK (longitude BETWEEN -180 AND 180),
          ADD CONSTRAINT ck_catalogs_global_has_no_point
            CHECK (coverage IS DISTINCT FROM 'global' OR latitude IS NULL)
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE catalogs
          DROP CONSTRAINT ck_catalogs_global_has_no_point,
          DROP CONSTRAINT ck_catalogs_longitude_in_range,
          DROP CONSTRAINT ck_catalogs_latitude_in_range,
          DROP CONSTRAINT ck_catalogs_point_is_a_pair,
          DROP COLUMN longitude,
          DROP COLUMN latitude
        """
    )
