"""Boundary shapes, for turning a reader's coordinates into a country and subdivisions.

One row per piece of a shape: the loader cuts large shapes so a lookup reads a small piece.
`source` names the dataset (`natural-earth-admin0`, …), so a dataset is reloaded by replacing its
own rows and several can sit side by side. A row with no `subdivision_code` places a reader in a
country only: a country shape, or a region whose code our ISO table does not hold. Removing a
subdivision from our table leaves its shapes at country level, as the loader would. Loaded by
`make boundaries`, not here: the files are tens of megabytes, and every test database runs every
migration.

No ORM model: SQLAlchemy cannot reflect `geometry` without another package, so the table is read
with raw SQL and left out of autogenerate (`include_name` in `registry/db/base.py`).

Revision ID: c5e1a9d47b02
Revises: b8d4f02a6c31
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c5e1a9d47b02"
down_revision: str | None = "b8d4f02a6c31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE boundaries (
          id bigint GENERATED ALWAYS AS IDENTITY,
          source text NOT NULL,
          country_alpha2 char(2) NOT NULL,
          subdivision_code text,
          area geometry(MultiPolygon, 4326) NOT NULL,
          CONSTRAINT pk_boundaries PRIMARY KEY (id),
          CONSTRAINT fk_boundaries_country_alpha2_countries
            FOREIGN KEY (country_alpha2) REFERENCES countries (alpha2),
          CONSTRAINT fk_boundaries_subdivision_code_subdivisions
            FOREIGN KEY (subdivision_code) REFERENCES subdivisions (code) ON DELETE SET NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_boundaries_area ON boundaries USING gist (area)")


def downgrade() -> None:
    op.execute("DROP TABLE boundaries")
