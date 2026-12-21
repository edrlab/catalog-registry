"""Catalog persistence. The only module that writes SQL for catalogs.

Two kinds of read, deliberately different:

* **The public reads** (the top-level feed, one catalog) are one statement each: the
  catalogs and every child in a single round trip, mapped to the plain `CatalogView` the renderer
  reads. They run on the read pool, which carries a timeout and read-only mode on the connection.
* **The importers' lookups** (`fetch_catalog_by_identity_*`) load attached ORM objects with
  `selectinload`, because the import then changes them. `lazy="raise_on_sql"` on the models turns a
  forgotten eager load into a loud failure rather than an N+1 nobody notices.
"""

import uuid
from collections.abc import Sequence
from typing import Final

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from registry.core.errors import NotFoundError
from registry.db.models.catalog import Catalog
from registry.domain.catalog_view import CatalogView
from registry.domain.links import IDENTITY_RELS
from registry.domain.restrictions import Restrictions
from registry.repositories.catalog_rows import (
    CATALOG_COLUMNS,
    build_catalog_from_row,
    fetch_rows,
)
from registry.repositories.place_repository import LOCATED_CATALOGS

#: The feed and a single catalog may take a moment on a big registry, but not forever: a read that
#: runs past this is cancelled and answered with a 503. Search has its own, much shorter.
READ_STATEMENT_TIMEOUT_MS: Final = 10_000

#: Sent once per connection to the read pool (`build_read_engine`). Read-only because these
#: endpoints must never write.
READ_CONNECTION_SETTINGS: Final = {
    "statement_timeout": str(READ_STATEMENT_TIMEOUT_MS),
    "default_transaction_read_only": "on",
}

#: The top-level feed's only query. Hits `ix_catalogs_recommended`. Newest first, then title, then
#: id. The seed writes `created_at` staggered by position in the file (the feed's order), title
#: breaks a tie between rows inserted in one transaction, and id breaks the rest, because a title
#: is not unique. Without a last, total tie-break two such rows could swap places between runs.
_RECOMMENDED = text(
    f"""
SELECT {CATALOG_COLUMNS}
  FROM catalogs c
 WHERE c.recommended AND c.status = 'published'
 ORDER BY c.created_at DESC, c.title, c.id
"""
)

#: `status` is filtered because `GET /catalogs/{id}` is unauthenticated: a draft is somebody's
#: unreviewed submission and an archived catalog was withdrawn, and an id is not an access control.
#: An unpublished catalog is served on purpose: it is reachable by its direct link, never listed.
#: `recommended` is not filtered: a published catalog that is simply not recommended is a real one.
_VISIBLE_BY_ID = text(
    f"""
SELECT {CATALOG_COLUMNS}
  FROM catalogs c
 WHERE c.id = :catalog_id AND c.status IN ('published', 'unpublished')
"""
)

_LOCATED = text(LOCATED_CATALOGS.replace("{columns}", CATALOG_COLUMNS))

#: The hosts of the feeds the registry lists, for the dev console's deployed `/dev/fetch`.
#: The host is what sits between `://` and the path of a `catalog` link.
_REGISTERED_HOSTS = text(
    r"""
SELECT DISTINCT lower(substring(href FROM '^https?://([^/:?#@]+)')) AS host
  FROM links
 WHERE rel::text = 'catalog'
"""
)

EAGER_COLLECTIONS = (
    selectinload(Catalog.kinds),
    selectinload(Catalog.publication_types),
    selectinload(Catalog.languages),
    selectinload(Catalog.subdivisions),
    selectinload(Catalog.links),
)


class CatalogRepository:
    """Satisfies `CatalogReader`. The service owns the transaction, not this class, a
    repository that commits cannot be composed into a larger unit of work."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def fetch_recommended_catalogs(self) -> Sequence[CatalogView]:
        """The top-level feed's only query, in one statement. The service applies the primary,
        language-based sort on top of this order."""
        rows = await fetch_rows(self._session, _RECOMMENDED, {})
        return [build_catalog_from_row(row) for row in rows]

    async def fetch_located_catalogs(
        self,
        *,
        lat: float | None,
        lon: float | None,
        near_metres: int,
        nearby_metres: int,
        restrictions: Restrictions,
        cap: int,
    ) -> Sequence[CatalogView]:
        """`/locate`'s catalogs for a point, ranked, in one statement. No point: global only."""
        rows = await fetch_rows(
            self._session,
            _LOCATED,
            {
                "lat": lat,
                "lon": lon,
                "near_metres": near_metres,
                "nearby_metres": nearby_metres,
                "opds": restrictions.opds,
                "no_open": restrictions.no_open,
                "no_audiobook": restrictions.no_audiobook,
                "cap": cap,
            },
        )
        return [build_catalog_from_row(row) for row in rows]

    async def fetch_catalog_by_id(self, catalog_id: uuid.UUID) -> CatalogView | None:
        """Read one published catalog in one statement. None when it does not exist, or is not
        public."""
        rows = await fetch_rows(self._session, _VISIBLE_BY_ID, {"catalog_id": catalog_id})
        return build_catalog_from_row(rows[0]) if rows else None

    async def fetch_registered_hosts(self) -> frozenset[str]:
        """Every host that appears in a `catalog` link, lowercased."""
        rows = await fetch_rows(self._session, _REGISTERED_HOSTS, {})
        return frozenset(row["host"] for row in rows if row["host"])

    async def load_catalog_by_id(self, catalog_id: uuid.UUID) -> CatalogView:
        """Read one catalog, raising if it is absent. `load_` raises where `fetch_` returns
        None."""
        catalog = await self.fetch_catalog_by_id(catalog_id)
        if catalog is None:
            raise NotFoundError(f"no catalog with id {catalog_id}")
        return catalog

    async def fetch_catalog_by_identity_id(self, catalog_id: uuid.UUID) -> Catalog | None:
        """The import's lookup for a document that names its own id. No `status` filter.

        `fetch_catalog_by_id` is the *public* read and hides anything not `published`. Using it
        here would make the seed unable to see a draft row holding this id, so the import
        would try to insert a duplicate primary key rather than update it. The seed runs as the
        operator, not as a reader; `status` is its business.
        """
        statement = select(Catalog).where(Catalog.id == catalog_id).options(*EAGER_COLLECTIONS)
        return (await self._session.scalars(statement)).unique().first()

    async def fetch_catalog_by_identity_href(self, href: str) -> Catalog | None:
        """Look a catalog up by the identity the seed and `add` both upsert on.

        Constrained to `IDENTITY_RELS`. Matching *any* link with this href would let a new
        catalog whose feed URL happens to equal another catalog's `search` or `icon` target
        overwrite that unrelated row.
        """
        # Imported here, not at module level: it would be a circular import.
        from registry.db.models.link import Link  # noqa: PLC0415

        statement = (
            select(Catalog)
            .join(Link, Link.catalog_id == Catalog.id)
            .where(Link.href == href, Link.rel.in_(IDENTITY_RELS))
            .options(*EAGER_COLLECTIONS)
        )
        return (await self._session.scalars(statement)).unique().first()
