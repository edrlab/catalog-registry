"""The admin API's reads and writes. Reads: counts, the filtered catalog list, what the filters can offer, and countries.

Each public method is one statement: the list returns its page of catalogs with their places
and languages, and the total, in a single round trip. Counting happens in SQL.

The list's `ORDER BY` is picked from `_ORDER`, never built from the request, so a sort value cannot
reach the statement as text.
"""

# ruff: noqa: E501 - SQL kept on the lines the statement reads best on

import json
import uuid
from collections.abc import Sequence
from typing import Any, Final

from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from registry.core.errors import DuplicateCatalogError
from registry.db.models.catalog import Catalog
from registry.domain.admin_models import (
    AdminCatalogDetail,
    AdminCatalogLink,
    AdminCatalogPage,
    AdminCatalogQuery,
    AdminCatalogRow,
    AdminCatalogState,
    AdminCountryDetail,
    AdminCountryPage,
    AdminCountryRow,
    AdminStats,
    AdminSubdivision,
    UsedCountry,
    UsedLanguage,
    UsedPlaces,
)
from registry.domain.catalog_document import build_identity_href
from registry.domain.enums import CatalogStatus
from registry.repositories.catalog_documents import (
    build_catalog,
    build_document_from_catalog,
    persist_catalog_contents,
)
from registry.repositories.catalog_repository import EAGER_COLLECTIONS
from registry.repositories.catalog_rows import fetch_rows

_STATS: Final = text(
    """
SELECT count(*) FILTER (WHERE status = 'draft') AS draft,
       count(*) FILTER (WHERE status = 'published') AS published,
       count(*) FILTER (WHERE status = 'unpublished') AS unpublished,
       count(*) FILTER (WHERE status = 'archived') AS archived,
       count(*) FILTER (WHERE status = 'published' AND recommended) AS recommended
  FROM catalogs
"""
)

#: Countries and languages that at least one catalog (of any status) uses. English country names,
#: English because the admin API is; the code is the fallback for a country without one.
_USED_PLACES: Final = text(
    """
SELECT
  (SELECT coalesce(jsonb_agg(jsonb_build_object('code', x.code, 'name', x.name, 'count', x.n)), '[]'::jsonb)
     FROM (SELECT c.country_code AS code,
                  coalesce((SELECT n.name FROM country_names n
                             WHERE n.country_code = c.country_code AND n.language_tag = 'en'
                             ORDER BY n.name LIMIT 1), c.country_code) AS name,
                  count(*) AS n
             FROM catalogs c WHERE c.country_code IS NOT NULL GROUP BY c.country_code) x) AS countries,
  (SELECT coalesce(jsonb_agg(jsonb_build_object('tag', y.tag, 'count', y.n)), '[]'::jsonb)
     FROM (SELECT language_tag AS tag, count(*) AS n
             FROM catalog_languages GROUP BY language_tag) y) AS languages
"""
)

_ORDER: Final = {
    "name": "m.sort_name, m.id",
    "-name": "m.sort_name DESC, m.id",
    "kind": "m.sort_kind NULLS LAST, m.sort_name, m.id",
    "status": "m.status, m.sort_name, m.id",
}

#: One catalog's list columns, `c` being the catalog. Shared by the list and the detail, so the
#: two can never describe a catalog differently.
_ROW_COLUMNS: Final = """
       c.id::text AS id, c.title AS name, c.status::text AS status, c.recommended, c.version,
       c.color::text AS color, c.coverage::text AS coverage, c.city, c.country_code,
       (SELECT lower(substring(k.href FROM '^https?://([^/:?#@]+)')) FROM links k
         WHERE k.catalog_id = c.id AND k.rel IN ('catalog', 'shelf')
         ORDER BY (k.rel = 'catalog') DESC, k.href LIMIT 1) AS host,
       (SELECT k.href FROM links k WHERE k.catalog_id = c.id AND k.rel = 'icon'
         ORDER BY k.href LIMIT 1) AS icon_url,
       (SELECT coalesce(array_agg(k.kind::text ORDER BY k.kind), '{}') FROM catalog_kinds k
         WHERE k.catalog_id = c.id) AS kinds,
       (SELECT n.name FROM country_names n
         WHERE n.country_code = c.country_code AND n.language_tag = 'en'
         ORDER BY n.name LIMIT 1) AS country_name,
       (SELECT n.name FROM catalog_subdivisions s
          JOIN subdivision_names n ON n.subdivision_code = s.subdivision_code AND n.language_tag = 'en'
         WHERE s.catalog_id = c.id ORDER BY s.subdivision_code, n.name LIMIT 1) AS subdivision,
       (SELECT coalesce(array_agg(l.language_tag ORDER BY l.position, l.language_tag), '{}')
          FROM catalog_languages l WHERE l.catalog_id = c.id) AS languages"""

#: `m` is the filtered set; the heavy columns are read only for the page. The first host in the
#: statement is the browse link's, the one a person recognises. The search text is split into
#: words and every word must occur in the folded title, host, city, or any-language country or
#: subdivision name; `public.fold` is the database's own folding.
#: The country `none` arrives uppercased with the codes, as `NONE`, and asks for no country.
_LIST: Final = """
WITH matched AS (
  SELECT c.id, c.status, lower(c.title) AS sort_name, {sort_kind} AS sort_kind
    FROM catalogs c
   WHERE c.status = ANY (CAST(:statuses AS catalog_status[]))
     AND (CAST(:kinds AS text[]) IS NULL OR EXISTS (
           SELECT 1 FROM catalog_kinds k
            WHERE k.catalog_id = c.id AND k.kind::text = ANY (CAST(:kinds AS text[]))))
     AND (CAST(:coverages AS text[]) IS NULL OR c.coverage::text = ANY (CAST(:coverages AS text[])))
     AND (CAST(:publication_types AS text[]) IS NULL OR EXISTS (
           SELECT 1 FROM catalog_publication_types p
            WHERE p.catalog_id = c.id AND p.publication_type::text = ANY (CAST(:publication_types AS text[]))))
     AND (CAST(:countries AS text[]) IS NULL OR c.country_code = ANY (CAST(:countries AS text[]))
          OR (c.country_code IS NULL AND 'NONE' = ANY (CAST(:countries AS text[]))))
     AND (CAST(:languages AS text[]) IS NULL OR EXISTS (
           SELECT 1 FROM catalog_languages l
            WHERE l.catalog_id = c.id AND l.language_tag = ANY (CAST(:languages AS text[]))))
     AND (CAST(:recommended AS boolean) IS NULL OR c.recommended = CAST(:recommended AS boolean))
     AND (CAST(:words AS text[]) IS NULL OR NOT EXISTS (
           SELECT 1
             FROM unnest(CAST(:words AS text[])) AS w(word),
                  LATERAL (SELECT public.fold(concat_ws(' ', c.title, c.city,
                    (SELECT substring(k.href FROM '^https?://([^/:?#@]+)') FROM links k
                      WHERE k.catalog_id = c.id AND k.rel IN ('catalog', 'shelf') LIMIT 1),
                    (SELECT string_agg(n.name, ' ') FROM country_names n
                      WHERE n.country_code = c.country_code),
                    (SELECT string_agg(n.name, ' ') FROM catalog_subdivisions s
                       JOIN subdivision_names n ON n.subdivision_code = s.subdivision_code
                      WHERE s.catalog_id = c.id))) AS hay) h
            WHERE strpos(h.hay, public.fold(w.word)) = 0))
), paged AS (
  -- The page is cut first (a top-N sort that stays in memory), then numbered: numbering the whole
  -- filtered set sorted every catalog to disk, 0.7 s at 100k catalogs.
  SELECT m.id, row_number() OVER (ORDER BY {order}) AS pos
    FROM (SELECT * FROM matched m ORDER BY {order} LIMIT :limit OFFSET :offset) m
)
SELECT (SELECT count(*) FROM matched) AS total,
{columns}
  FROM (SELECT 1) AS one
  LEFT JOIN paged ON true
  LEFT JOIN catalogs c ON c.id = paged.id
 ORDER BY paged.pos
"""
#: Only the kind sort reads a catalog's kinds for every match; the other sorts never pay for it.
_SORT_KIND: Final = "(SELECT min(k.kind::text) FROM catalog_kinds k WHERE k.catalog_id = c.id)"
_LISTS: Final = {
    sort: text(
        _LIST.format(
            order=order,
            columns=_ROW_COLUMNS,
            sort_kind=_SORT_KIND if sort == "kind" else "CAST(NULL AS text)",
        )
    )
    for sort, order in _ORDER.items()
}

#: One catalog with everything the detail page shows, in one statement. A malformed id never
#: reaches it: the service answers 404 first.
_DETAIL: Final = text(
    "SELECT"
    + _ROW_COLUMNS
    + """,
       c.description, c.latitude, c.longitude, c.created_at, c.updated_at, c.published_at,
       c.submitter_name, c.submitter_email,
       (SELECT coalesce(array_agg(p.publication_type::text ORDER BY p.publication_type::text), '{}')
          FROM catalog_publication_types p WHERE p.catalog_id = c.id) AS publication_types,
       (SELECT coalesce(jsonb_agg(jsonb_build_object(
                 'code', s.subdivision_code,
                 'name', (SELECT n.name FROM subdivision_names n
                           WHERE n.subdivision_code = s.subdivision_code AND n.language_tag = 'en'
                           ORDER BY n.name LIMIT 1))
               ORDER BY s.subdivision_code), '[]'::jsonb)
          FROM catalog_subdivisions s WHERE s.catalog_id = c.id) AS subdivision_list,
       (SELECT coalesce(jsonb_agg(jsonb_build_object(
                 'rel', k.rel::text, 'href', k.href, 'type', k.media_type, 'title', k.title,
                 'templated', k.templated, 'authentication', k.authentication)
               ORDER BY k.rel::text, k.href), '[]'::jsonb)
          FROM links k WHERE k.catalog_id = c.id) AS links
  FROM catalogs c
 WHERE c.id = CAST(:catalog_id AS uuid)
"""
)


#: Every country some catalog uses (any status, as `filter-options`), with its published catalogs,
#: in one statement and one pass over `catalogs`. `published` is the predicate
#: `/admin/catalogs?country=XX` uses by default, so the two counts always agree. The search text
#: matches a name in any language, folded, or the ISO code exactly. The English name is
#: the alphabetically first, the rule the catalog columns use.
_COUNTRIES: Final = text(
    """
WITH matched AS (
  SELECT k.alpha2 AS code,
         coalesce((SELECT n.name FROM country_names n
                    WHERE n.country_code = k.alpha2 AND n.language_tag = 'en'
                    ORDER BY n.name LIMIT 1), k.alpha2) AS name,
         u.published
    FROM (SELECT country_code, count(*) FILTER (WHERE status = 'published') AS published
            FROM catalogs WHERE country_code IS NOT NULL GROUP BY country_code) u
    JOIN countries k ON k.alpha2 = u.country_code
   WHERE (CAST(:q AS text) IS NULL OR k.alpha2 = upper(CAST(:q AS text)) OR EXISTS (
           SELECT 1 FROM country_names n
            WHERE n.country_code = k.alpha2
              AND strpos(public.fold(n.name), public.fold(CAST(:q AS text))) > 0))
), paged AS (
  SELECT * FROM matched ORDER BY published DESC, name, code LIMIT :limit OFFSET :offset
)
SELECT (SELECT count(*) FROM matched) AS total, p.code, p.name, p.published
  FROM (SELECT 1) AS one
  LEFT JOIN paged p ON true
 ORDER BY p.published DESC, p.name, p.code
"""
)

#: One country with its languages, subdivision types and catalog counts, in one statement.
#: The available types are those the database knows for the country: the offered ones and those
#: its subdivisions carry. ISO 3166-2's full vocabulary is not loaded yet.
_COUNTRY: Final = text(
    """
SELECT k.alpha2 AS code,
       coalesce((SELECT n.name FROM country_names n
                  WHERE n.country_code = k.alpha2 AND n.language_tag = 'en'
                  ORDER BY n.name LIMIT 1), k.alpha2) AS name,
       (SELECT coalesce(array_agg(l.language_tag ORDER BY l.language_tag), '{}')
          FROM country_languages l WHERE l.country_code = k.alpha2) AS language_tags,
       (SELECT coalesce(jsonb_agg(jsonb_build_object(
                 'key', t.subdivision_type,
                 'subdivisions', (SELECT coalesce(jsonb_agg(jsonb_build_object('code', d.code, 'name', d.name)
                                           ORDER BY d.name NULLS LAST, d.code), '[]'::jsonb)
                                    FROM (SELECT s.code,
                                                 (SELECT n.name FROM subdivision_names n
                                                   WHERE n.subdivision_code = s.code AND n.language_tag = 'en'
                                                   ORDER BY n.name LIMIT 1) AS name
                                            FROM subdivisions s
                                           WHERE s.country_alpha2 = k.alpha2
                                             AND s.subdivision_type = t.subdivision_type) d))
               ORDER BY t.subdivision_type), '[]'::jsonb)
          FROM country_subdivision_types t WHERE t.country_code = k.alpha2) AS subdivision_types,
       (SELECT coalesce(array_agg(x.key ORDER BY x.key), '{}')
          FROM (SELECT t.subdivision_type AS key FROM country_subdivision_types t
                 WHERE t.country_code = k.alpha2
                UNION
                SELECT s.subdivision_type FROM subdivisions s
                 WHERE s.country_alpha2 = k.alpha2 AND s.subdivision_type IS NOT NULL) x)
         AS available_subdivision_types,
       s.draft, s.published, s.unpublished, s.archived, s.recommended,
       (SELECT coalesce(jsonb_object_agg(y.kind, y.n), '{}'::jsonb)
          FROM (SELECT ck.kind::text AS kind, count(*) AS n
                  FROM catalog_kinds ck JOIN catalogs c ON c.id = ck.catalog_id
                 WHERE c.country_code = k.alpha2 AND c.status = 'published'
                 GROUP BY ck.kind) y) AS by_kind
  FROM countries k
  CROSS JOIN LATERAL (
    SELECT count(*) FILTER (WHERE c.status = 'draft') AS draft,
           count(*) FILTER (WHERE c.status = 'published') AS published,
           count(*) FILTER (WHERE c.status = 'unpublished') AS unpublished,
           count(*) FILTER (WHERE c.status = 'archived') AS archived,
           count(*) FILTER (WHERE c.status = 'published' AND c.recommended) AS recommended
      FROM catalogs c WHERE c.country_code = k.alpha2) s
 WHERE k.alpha2 = :code
"""
)


def _array_or_none(values: list[str] | Any) -> list[str] | None:
    """An empty filter means "no filter", which SQL sees as NULL."""
    return list(values) if values else None


def _json(value: Any) -> Any:
    """asyncpg hands jsonb back as text."""
    return json.loads(value) if isinstance(value, str) else value


def _build_row(row: Any) -> AdminCatalogRow:
    return AdminCatalogRow(
        id=row["id"],
        name=row["name"],
        host=row["host"],
        color=row["color"],
        icon_url=row["icon_url"],
        kinds=list(row["kinds"]),
        coverage=row["coverage"],
        city=row["city"],
        subdivision=row["subdivision"],
        country_code=row["country_code"],
        country_name=row["country_name"],
        languages=list(row["languages"]),
        status=CatalogStatus(row["status"]),
        recommended=row["recommended"],
        version=row["version"],
    )


class AdminRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def fetch_admin_stats(self) -> AdminStats:
        (row,) = await fetch_rows(self._session, _STATS, {})
        return AdminStats(
            by_status={status.value: row[status.value] for status in CatalogStatus},
            recommended=row["recommended"],
        )

    async def fetch_used_places(self) -> UsedPlaces:
        (row,) = await fetch_rows(self._session, _USED_PLACES, {})
        countries, languages = _json(row["countries"]), _json(row["languages"])
        return UsedPlaces(
            countries=[UsedCountry(c["code"], c["name"], c["count"]) for c in countries],
            languages=[UsedLanguage(item["tag"], item["count"]) for item in languages],
        )

    async def fetch_admin_catalogs(self, query: AdminCatalogQuery) -> AdminCatalogPage:
        rows = await fetch_rows(
            self._session,
            _LISTS[query.sort],
            {
                "statuses": [status.value for status in query.statuses],
                "kinds": _array_or_none(query.kinds),
                "coverages": _array_or_none(query.coverages),
                "publication_types": _array_or_none(query.publication_types),
                "countries": _array_or_none(query.countries),
                "languages": _array_or_none(query.languages),
                "recommended": query.recommended,
                "words": _array_or_none(query.words),
                "limit": query.per_page,
                "offset": (query.page - 1) * query.per_page,
            },
        )
        # One row always comes back, so the total survives a page past the end; its catalog
        # columns are NULL then.
        return AdminCatalogPage(
            total=rows[0]["total"],
            rows=[_build_row(row) for row in rows if row["id"] is not None],
        )

    async def fetch_admin_catalog(self, catalog_id: str) -> AdminCatalogDetail | None:
        rows = await fetch_rows(self._session, _DETAIL, {"catalog_id": catalog_id})
        if not rows:
            return None
        row = rows[0]
        return AdminCatalogDetail(
            row=_build_row(row),
            description=row["description"],
            publication_types=list(row["publication_types"]),
            subdivisions=[
                AdminSubdivision(code=item["code"], name=item["name"])
                for item in _json(row["subdivision_list"])
            ],
            links=[
                AdminCatalogLink(
                    rel=item["rel"],
                    href=item["href"],
                    media_type=item["type"],
                    title=item["title"],
                    templated=item["templated"],
                    authentication=item["authentication"],
                )
                for item in _json(row["links"])
            ],
            latitude=row["latitude"],
            longitude=row["longitude"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            published_at=row["published_at"],
            submitter_name=row["submitter_name"],
            submitter_email=row["submitter_email"],
        )

    async def fetch_admin_countries(
        self, q: str | None, page: int, per_page: int
    ) -> AdminCountryPage:
        rows = await fetch_rows(
            self._session,
            _COUNTRIES,
            {"q": q, "limit": per_page, "offset": (page - 1) * per_page},
        )
        return AdminCountryPage(
            total=rows[0]["total"],
            rows=[
                AdminCountryRow(row["code"], row["name"], row["published"])
                for row in rows
                if row["code"] is not None
            ],
        )

    async def fetch_admin_catalog_by_href(
        self, href: str, derived_id: str
    ) -> tuple[str, str] | None:
        row = (
            await self._session.execute(_CATALOG_BY_HREF, {"href": href, "id": derived_id})
        ).first()
        return (row.id, row.name) if row else None

    async def fetch_admin_country(self, code: str) -> AdminCountryDetail | None:
        rows = await fetch_rows(self._session, _COUNTRY, {"code": code})
        if not rows:
            return None
        row = rows[0]
        return AdminCountryDetail(
            code=row["code"],
            name=row["name"],
            language_tags=list(row["language_tags"]),
            subdivision_types=[
                (
                    item["key"],
                    [
                        AdminSubdivision(code=s["code"], name=s["name"])
                        for s in item["subdivisions"]
                    ],
                )
                for item in _json(row["subdivision_types"])
            ],
            available_subdivision_types=list(row["available_subdivision_types"]),
            by_status={status.value: row[status.value] for status in CatalogStatus},
            recommended=row["recommended"],
            by_kind=dict(_json(row["by_kind"])),
        )


#: The catalog that already uses *href* as its identity (`catalog` or `shelf`), else the one whose
#: id is derived from *href*: created from it, it has since moved, and its id still blocks a new
#: catalog created from that address.
_CATALOG_BY_HREF: Final = text(
    """
SELECT id, name FROM (
  SELECT c.id::text AS id, c.title AS name, 0 AS rank
    FROM links l JOIN catalogs c ON c.id = l.catalog_id
   WHERE l.rel IN ('catalog', 'shelf') AND l.href = :href
  UNION ALL
  SELECT c.id::text, c.title, 1 FROM catalogs c WHERE c.id = CAST(:id AS uuid)
) owners
ORDER BY rank
LIMIT 1
"""
)


#: `FOR UPDATE` holds the row until the commit, so two editors acting at once are applied one after
#: the other: the second sees the first's version and gets a conflict instead of overwriting it.
_LOCK_CATALOG: Final = text(
    "SELECT status::text AS status, version FROM catalogs WHERE id = CAST(:id AS uuid) FOR UPDATE"
)

#: `updated_at` is set by the `catalogs_set_updated_at` trigger, and `catalog_search` follows the
#: status through `catalogs_refresh_search`. `published_at` is when it last went live; an
#: unpublished or archived catalog keeps the date it had (`ck_catalogs_published_when_published`).
_SET_STATUS: Final = text(
    """
UPDATE catalogs
   SET status = CAST(:status AS catalog_status),
       version = version + 1,
       published_at = CASE WHEN CAST(:status AS catalog_status) = 'published' THEN now() ELSE published_at END
 WHERE id = CAST(:id AS uuid)
"""
)

#: Setting the value it already has changes nothing, so the version stays and nobody else who has
#: the page open is told it changed.
_SET_RECOMMENDED: Final = text(
    "UPDATE catalogs SET recommended = :recommended, version = version + 1"
    " WHERE id = CAST(:id AS uuid) AND recommended IS DISTINCT FROM :recommended"
)


#: Whether the country is known, which subdivision codes are not, and which known ones lie in
#: another country (all of them when the country is null), in one round trip. Country and
#: subdivisions are foreign keys; checked first so the answer names the field, not a constraint.
_UNKNOWN_PLACES: Final = text(
    """
SELECT (CAST(:country AS text) IS NULL
        OR EXISTS (SELECT 1 FROM countries WHERE alpha2 = CAST(:country AS text))) AS country_known,
       coalesce((SELECT array_agg(c.code ORDER BY c.code)
                   FROM unnest(CAST(:subdivisions AS text[])) AS c(code)
                  WHERE NOT EXISTS (SELECT 1 FROM subdivisions s WHERE s.code = c.code)),
                CAST('{}' AS text[])) AS unknown_subdivisions,
       coalesce((SELECT array_agg(s.code ORDER BY s.code)
                   FROM subdivisions s
                  WHERE s.code = ANY (CAST(:subdivisions AS text[]))
                    AND s.country_alpha2 IS DISTINCT FROM CAST(:country AS text)),
                CAST('{}' AS text[])) AS foreign_subdivisions
"""
)

#: Whether the catalog with this id still uses this href as its identity.
_STILL_AT_HREF: Final = text(
    "SELECT EXISTS (SELECT 1 FROM links WHERE catalog_id = CAST(:id AS uuid)"
    " AND rel IN ('catalog', 'shelf') AND href = :href)"
)

_DELETE_CATALOG: Final = text("DELETE FROM catalogs WHERE id = CAST(:id AS uuid)")

#: Concurrent changes to one country's types are applied one after the other.
_LOCK_COUNTRY: Final = text("SELECT alpha2 FROM countries WHERE alpha2 = :code FOR UPDATE")
#: The types a country may offer: those it offers now, and those its subdivisions have.
_AVAILABLE_TYPES: Final = text(
    """
SELECT subdivision_type FROM country_subdivision_types WHERE country_code = :code
 UNION
SELECT subdivision_type FROM subdivisions
 WHERE country_alpha2 = :code AND subdivision_type IS NOT NULL
"""
)
_CLEAR_TYPES: Final = text("DELETE FROM country_subdivision_types WHERE country_code = :code")
_ADD_TYPES: Final = text(
    "INSERT INTO country_subdivision_types (country_code, subdivision_type) "
    "SELECT :code, unnest(CAST(:keys AS text[]))"
)

#: The constraints that mean "this catalog already exists": its id (derived from the identity
#: href) or its identity href itself.
_DUPLICATE_CONSTRAINTS: Final = ("pk_catalogs", "uq_links_identity_href")


class AdminCatalogWriter:
    """The admin API's catalog writes, on the main (read-write) engine. Rows are built by the
    seed's own mapping (`repositories/catalog_documents.py`)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        #: The identity map holds objects weakly: without this reference the catalog that
        #: `fetch_catalog_document` built the document from is collected before the save.
        self._loaded: Catalog | None = None

    async def lock_admin_catalog(self, catalog_id: str) -> AdminCatalogState | None:
        row = (await self._session.execute(_LOCK_CATALOG, {"id": catalog_id})).first()
        return (
            AdminCatalogState(status=CatalogStatus(row.status), version=row.version)
            if row
            else None
        )

    async def persist_catalog_status(self, catalog_id: str, status: CatalogStatus) -> None:
        await self._session.execute(_SET_STATUS, {"id": catalog_id, "status": status.value})

    async def persist_catalog_recommended(self, catalog_id: str, recommended: bool) -> None:
        await self._session.execute(
            _SET_RECOMMENDED, {"id": catalog_id, "recommended": recommended}
        )

    async def commit_admin_write(self) -> None:
        await self._session.commit()

    async def fetch_unknown_places(
        self, country: str | None, subdivisions: Sequence[str]
    ) -> tuple[bool, list[str], list[str]]:
        row = (
            await self._session.execute(
                _UNKNOWN_PLACES, {"country": country, "subdivisions": list(subdivisions)}
            )
        ).one()
        return (
            row.country_known,
            list(row.unknown_subdivisions),
            list(row.foreign_subdivisions),
        )

    async def persist_new_catalog(
        self, document: dict[str, Any], catalog_id: uuid.UUID, *, publish: bool
    ) -> None:
        catalog = build_catalog(document, catalog_id, recommended=False)
        catalog.status = CatalogStatus.PUBLISHED if publish else CatalogStatus.DRAFT
        # ck_catalogs_published_when_published.
        catalog.published_at = func.now() if publish else None
        self._session.add(catalog)
        try:
            await self._flush_catalog()
        except DuplicateCatalogError:
            # The id is taken. If its catalog has since moved to another address, say so: nothing
            # uses this address now, yet a catalog created from it would get the same id.
            await self._session.rollback()
            href = build_identity_href(document)
            still_there = await self._session.scalar(
                _STILL_AT_HREF, {"id": str(catalog_id), "href": href}
            )
            if still_there is False:
                raise DuplicateCatalogError(
                    "A catalog created from this address already exists; it now uses another "
                    "address."
                ) from None
            raise

    async def fetch_catalog_document(self, catalog_id: str) -> dict[str, Any]:
        return build_document_from_catalog(await self._load_catalog(catalog_id))

    async def persist_catalog_document(self, catalog_id: str, document: dict[str, Any]) -> None:
        existing = await self._load_catalog(catalog_id)
        built = build_catalog(document, existing.id, recommended=existing.recommended)
        await persist_catalog_contents(self._session, existing, built)
        existing.version = Catalog.version + 1
        await self._flush_catalog()

    async def lock_country_types(self, code: str) -> list[str] | None:
        """The types *code* may offer, with the country locked; None if no such country."""
        if (await self._session.execute(_LOCK_COUNTRY, {"code": code})).first() is None:
            return None
        return list((await self._session.execute(_AVAILABLE_TYPES, {"code": code})).scalars())

    async def persist_country_types(self, code: str, keys: Sequence[str]) -> None:
        await self._session.execute(_CLEAR_TYPES, {"code": code})
        await self._session.execute(_ADD_TYPES, {"code": code, "keys": list(keys)})

    async def persist_catalog_deletion(self, catalog_id: str) -> None:
        await self._session.execute(_DELETE_CATALOG, {"id": catalog_id})

    async def _load_catalog(self, catalog_id: str) -> Catalog:
        # Already locked by `lock_admin_catalog` in this transaction. `get` answers from the
        # session when `fetch_catalog_document` loaded it already: an edit read it twice before
        # (six statements, one round trip each).
        catalog = await self._session.get(
            Catalog, uuid.UUID(catalog_id), options=list(EAGER_COLLECTIONS)
        )
        if catalog is None:
            raise LookupError(catalog_id)  # unreachable: the row is locked and exists
        self._loaded = catalog
        return catalog

    async def _flush_catalog(self) -> None:
        try:
            await self._session.flush()
        except IntegrityError as error:
            if any(name in str(error.orig) for name in _DUPLICATE_CONSTRAINTS):
                raise DuplicateCatalogError(
                    "Another catalog already has this catalog or shelf link."
                ) from None
            raise
