"""A reader's coordinates → the countries and subdivisions they are in or near, from `boundaries`.

`READER_PLACE` is a chain of CTEs ending in `reader_codes(kind, code, away)`, so the ranking
statement can include it and stay one round trip. `away` is 0 for a place the reader is in, else
the metres to it. A point inside no shape (a coast drawn too coarsely, a small island) takes the
nearest shape of each dataset within `COAST_FALLBACK_METRES`; beyond that it is in nothing.
Every shape within `:nearby_metres` is near. Subdivisions are expanded upward through
`parent_code`, so a reader in a department is also in its region, and one near a department is
near its region (unless in it).
"""

from dataclasses import dataclass
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from registry.repositories.catalog_rows import fetch_rows

#: How far a point outside every shape may be from the nearest one and still be placed in it.
COAST_FALLBACK_METRES: Final = 20_000

#: Candidates the fallback measures exactly, taken by bounding-box distance from the GiST index.
_FALLBACK_CANDIDATES: Final = 8

#: The reader's point; NULL when the request has no coordinates, which resolves to nothing. Cast,
#: since a NULL parameter otherwise has no type for `ST_MakePoint` to be chosen by.
_POINT: Final = "ST_SetSRID(ST_MakePoint(CAST(:lon AS float8), CAST(:lat AS float8)), 4326)"


def _box(metres: str) -> str:
    """The box, in degrees, holding every place within `metres` (a SQL expression) of the point.

    A degree of latitude is at least 110 574 m, one of longitude that times the cosine of the
    latitude. The longitude bound uses the box's edge farthest from the equator, where degrees
    are shortest, and spans every longitude once the box reaches a pole. Only shapes touching it
    are measured, so a point far out at sea is settled by the index alone.
    shortcut: the box does not wrap at ±180°, so a place across the antimeridian (Fiji, Chukotka)
    is neither the coast fallback nor near; wrap it if a catalog there ever needs it.
    """
    degrees = f"(CAST({metres} AS float8) / 110574)"
    far = f"LEAST(abs(CAST(:lat AS float8)) + {degrees}, 90)"
    # At a pole the half-width is 360°, so the box spans -180° to 180° from any reader longitude.
    return (
        f"ST_Expand({_POINT}, {degrees} / GREATEST(cos(radians({far})), {degrees} / 360),"
        f" {degrees})"
    )


_NEAR_BOX: Final = _box(str(COAST_FALLBACK_METRES))
_NEARBY_BOX: Final = _box(":nearby_metres")

READER_PLACE: Final = f"""
  reader AS (SELECT {_POINT} AS pt),
  inside AS (
    SELECT b.country_alpha2, b.subdivision_code
      FROM boundaries b, reader r
     WHERE ST_Covers(b.area, r.pt)
  ),
  nearest AS (
    SELECT DISTINCT ON (c.source) c.country_alpha2, c.subdivision_code
      FROM (SELECT b.source, b.country_alpha2, b.subdivision_code,
                   ST_Distance(b.area::geography, r.pt::geography) AS metres
              -- Candidates per dataset, so many pieces of one cannot crowd out the other. The
              -- point is written out, not joined from `reader`: a nearest-first order uses the
              -- GiST index only against a value fixed for the whole query.
              FROM (SELECT DISTINCT source FROM boundaries
                     WHERE area && {_NEAR_BOX} AND NOT EXISTS (SELECT 1 FROM inside)) s
              CROSS JOIN LATERAL (SELECT b.* FROM boundaries b
                                   WHERE b.source = s.source AND b.area && {_NEAR_BOX}
                                   ORDER BY b.area <-> {_POINT}
                                   LIMIT {_FALLBACK_CANDIDATES}) b, reader r) c
     WHERE c.metres <= {COAST_FALLBACK_METRES}
     ORDER BY c.source, c.metres
  ),
  hits(country_alpha2, subdivision_code, away) AS (
    SELECT country_alpha2, subdivision_code, 0::float8 FROM inside
    UNION SELECT country_alpha2, subdivision_code, 0 FROM nearest
    UNION
    SELECT b.country_alpha2, b.subdivision_code,
           ST_Distance(b.area::geography, r.pt::geography)
      FROM boundaries b, reader r
     WHERE b.area && {_NEARBY_BOX}
       AND ST_DWithin(b.area::geography, r.pt::geography, CAST(:nearby_metres AS float8))
  ),
  up(code, away) AS (
    SELECT subdivision_code, away FROM hits WHERE subdivision_code IS NOT NULL
    UNION
    SELECT s.parent_code, up.away FROM up JOIN subdivisions s ON s.code = up.code
     WHERE s.parent_code IS NOT NULL
  ),
  -- A place reached several ways (in it, near another of its pieces, through a child) keeps the
  -- closest, so a place the reader is in is never also near.
  reader_codes(kind, code, away) AS (
    SELECT 'country', country_alpha2, min(away) FROM hits GROUP BY country_alpha2
    UNION ALL SELECT 'subdivision', code, min(away) FROM up GROUP BY code
  )
"""

_RESOLVE = text(
    f"WITH RECURSIVE {READER_PLACE} SELECT kind, code, away FROM reader_codes ORDER BY 1, 2"
)

#: `/locate`'s answer, in one statement. Tiers, each catalog in its best one only:
#: 1. a point within `:near_metres` (the max distance setting), whatever the coverage but `global`
#:    (which has no point), nearest first: a city library, and also a small country's or a
#:    region's when it gave a point;
#: 2. `subdivisions` covering a subdivision the reader is in, the most specific match first (the
#:    depth of the deepest matching code: a department above its region);
#: 3. `subdivisions` covering one the reader is near, nearest first;
#: 4. `country` covering the reader's country;
#: 5. `country` covering one the reader is near, nearest first;
#: 6. `global`.
#: So a region across a border or a department line ranks above the reader's own country, never
#: above the reader's own region. No coverage is never returned. Ties break on title, then id.
#: `restrict` uses the flags search keeps per catalog, so the cap counts only catalogs the client
#: can use.
#: shortcut: every published catalog is scored, which is a scan; split the tiers into indexed
#: lookups (a GiST index on the point, the subdivision codes) when the table reaches tens of
#: thousands of catalogs.
LOCATED_CATALOGS: Final = f"""
WITH RECURSIVE {READER_PLACE},
  depth(code, level) AS (
    SELECT s.code, 0 FROM subdivisions s
      JOIN reader_codes r ON r.kind = 'subdivision' AND r.code = s.code AND r.away = 0
     WHERE s.parent_code IS NULL
    UNION ALL
    SELECT s.code, d.level + 1 FROM depth d
      JOIN subdivisions s ON s.parent_code = d.code
      JOIN reader_codes r ON r.kind = 'subdivision' AND r.code = s.code AND r.away = 0
  ),
  scored AS (
    SELECT c.id,
           ST_Distance(ST_SetSRID(ST_MakePoint(c.longitude, c.latitude), 4326)::geography,
                       (SELECT pt FROM reader)::geography) AS metres,
           (SELECT max(d.level) FROM catalog_subdivisions s
              JOIN depth d ON d.code = s.subdivision_code
             WHERE s.catalog_id = c.id) AS level,
           (SELECT min(r.away) FROM catalog_subdivisions s
              JOIN reader_codes r ON r.kind = 'subdivision' AND r.code = s.subdivision_code
             WHERE s.catalog_id = c.id AND r.away > 0) AS region_away,
           (SELECT r.away FROM reader_codes r
             WHERE r.kind = 'country' AND r.code = c.country_code) AS country_away,
           c.coverage
      FROM catalogs c
     WHERE c.status = 'published' AND c.coverage IS NOT NULL
       AND (NOT CAST(:opds AS boolean) OR EXISTS (SELECT 1 FROM catalog_search cs
             WHERE cs.catalog_id = c.id AND cs.has_opds_catalog))
       AND (NOT CAST(:no_open AS boolean) OR NOT EXISTS (SELECT 1 FROM catalog_search cs
             WHERE cs.catalog_id = c.id AND cs.is_open))
       AND (NOT CAST(:no_audiobook AS boolean) OR NOT EXISTS (SELECT 1 FROM catalog_search cs
             WHERE cs.catalog_id = c.id AND cs.audiobook_only))
  ),
  ranked AS (
    SELECT id, level,
           CASE
             WHEN coverage <> 'global' AND metres <= :near_metres THEN 1
             WHEN coverage = 'subdivisions' AND level IS NOT NULL THEN 2
             WHEN coverage = 'subdivisions' AND region_away IS NOT NULL THEN 3
             WHEN coverage = 'country' AND country_away = 0 THEN 4
             WHEN coverage = 'country' AND country_away IS NOT NULL THEN 5
             WHEN coverage = 'global' THEN 6
           END AS tier,
           CASE
             WHEN coverage <> 'global' AND metres <= :near_metres THEN metres
             WHEN coverage = 'subdivisions' THEN region_away
             WHEN coverage = 'country' THEN country_away
           END AS away
      FROM scored
  )
SELECT {{columns}}
  FROM ranked r JOIN catalogs c ON c.id = r.id
 WHERE r.tier IS NOT NULL
 ORDER BY r.tier, CASE WHEN r.tier = 2 THEN r.level END DESC NULLS LAST,
          CASE WHEN r.tier <> 2 THEN r.away END, c.title, c.id
 LIMIT :cap
"""


@dataclass(frozen=True, slots=True)
class ReaderPlace:
    countries: frozenset[str]
    #: The subdivisions the point is in, with every ancestor.
    subdivisions: frozenset[str]
    #: The countries and subdivisions within the nearby distance that the point is not in.
    near: frozenset[str] = frozenset()


async def fetch_reader_place(
    session: AsyncSession, *, lat: float, lon: float, nearby_metres: int = 0
) -> ReaderPlace:
    rows = await fetch_rows(
        session, _RESOLVE, {"lat": lat, "lon": lon, "nearby_metres": nearby_metres}
    )
    inside = [row for row in rows if row["away"] == 0]
    return ReaderPlace(
        countries=frozenset(row["code"] for row in inside if row["kind"] == "country"),
        subdivisions=frozenset(row["code"] for row in inside if row["kind"] == "subdivision"),
        near=frozenset(row["code"] for row in rows if row["away"] > 0),
    )
