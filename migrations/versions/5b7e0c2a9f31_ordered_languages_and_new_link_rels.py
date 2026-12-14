"""A catalog's languages keep the order its editor gave; links gain `register`, `contact`, `help`.

A reading app cannot tell which of a catalog's languages matters most, so the order is stored:
`catalog_languages.position`, 0 first. Rows already stored are numbered alphabetically, which is
the order every reader saw until now. The default lets code that predates the column keep
inserting while this revision deploys.

`register` is a page explaining how to sign up, `help` a help page, `contact` a web page, an email
(`mailto:`) or a phone number (`tel:`).

The downgrade deletes the links that use the new rels, since the old type cannot hold them.

Revision ID: 5b7e0c2a9f31
Revises: 6d2968bb025b
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5b7e0c2a9f31"
down_revision: str | None = "6d2968bb025b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_RELS = ("register", "contact", "help")
OLD_RELS = ("self", "catalog", "shelf", "icon", "authenticate", "alternate", "profile", "search")


def upgrade() -> None:
    op.add_column(
        "catalog_languages",
        sa.Column("position", sa.SmallInteger(), nullable=False, server_default="0"),
    )
    op.execute(
        """
        UPDATE catalog_languages l SET position = n.position
          FROM (SELECT catalog_id, language_tag,
                       row_number() OVER (PARTITION BY catalog_id ORDER BY language_tag) - 1
                         AS position
                  FROM catalog_languages) n
         WHERE l.catalog_id = n.catalog_id AND l.language_tag = n.language_tag
        """
    )
    for rel in NEW_RELS:
        op.execute(f"ALTER TYPE link_rel ADD VALUE IF NOT EXISTS '{rel}'")


def downgrade() -> None:
    new = ", ".join(f"'{rel}'" for rel in NEW_RELS)
    old = ", ".join(f"'{rel}'" for rel in OLD_RELS)
    op.execute(f"DELETE FROM links WHERE rel::text IN ({new})")
    # Both compare `rel` with constants of the old type, which Postgres cannot carry across.
    op.execute("ALTER TABLE links DROP CONSTRAINT ck_links_templated_only_search")
    op.execute("DROP INDEX uq_links_identity_href")
    op.execute("ALTER TYPE link_rel RENAME TO link_rel_old")
    op.execute(f"CREATE TYPE link_rel AS ENUM ({old})")
    op.execute("ALTER TABLE links ALTER COLUMN rel TYPE link_rel USING rel::text::link_rel")
    op.execute("DROP TYPE link_rel_old")
    op.execute(
        "ALTER TABLE links ADD CONSTRAINT ck_links_templated_only_search"
        " CHECK (NOT templated OR rel = 'search')"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_links_identity_href ON links (href)"
        " WHERE rel IN ('catalog', 'shelf')"
    )
    op.drop_column("catalog_languages", "position")
