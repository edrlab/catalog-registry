"""A reader's coordinates → the countries and subdivisions they are in, from `boundaries`.

`READER_PLACE` is a chain of CTEs ending in `reader_codes(kind, code)`, so the ranking statement can
include it and stay one round trip. A point inside no shape (a coast drawn too coarsely, a small
island) takes the nearest shape of each dataset within `COAST_FALLBACK_METRES`; beyond that it is
at sea and resolves to nothing. Subdivisions are expanded upward through `parent_code`, so a
reader in a department is also in its region.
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

READER_PLACE: Final = f"""
  reader AS (SELECT ST_SetSRID(ST_MakePoint(:lon, :lat), 4326) AS pt),
  inside AS (
    SELECT b.country_alpha2, b.subdivision_code
      FROM boundaries b, reader r
     WHERE ST_Covers(b.area, r.pt)
  ),
  nearest AS (
    SELECT DISTINCT ON (c.source) c.country_alpha2, c.subdivision_code
      FROM (SELECT b.source, b.country_alpha2, b.subdivision_code,
                   ST_Distance(b.area::geography, r.pt::geography) AS metres
              -- The point is written out, not joined from `reader`: a nearest-first order uses
              -- the GiST index only against a value fixed for the whole query.
              FROM (SELECT b.* FROM boundaries b
                     WHERE NOT EXISTS (SELECT 1 FROM inside)
                     ORDER BY b.area <-> ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)
                     LIMIT {_FALLBACK_CANDIDATES}) b, reader r) c
     WHERE c.metres <= {COAST_FALLBACK_METRES}
     ORDER BY c.source, c.metres
  ),
  hits AS (SELECT * FROM inside UNION SELECT * FROM nearest),
  up(code) AS (
    SELECT subdivision_code FROM hits WHERE subdivision_code IS NOT NULL
    UNION
    SELECT s.parent_code FROM up JOIN subdivisions s ON s.code = up.code
     WHERE s.parent_code IS NOT NULL
  ),
  reader_codes(kind, code) AS (
    SELECT 'country', country_alpha2 FROM hits
    UNION SELECT 'subdivision', code FROM up
  )
"""

_RESOLVE = text(f"WITH RECURSIVE {READER_PLACE} SELECT kind, code FROM reader_codes ORDER BY 1, 2")


@dataclass(frozen=True, slots=True)
class ReaderPlace:
    countries: frozenset[str]
    #: The subdivisions the point is in, with every ancestor.
    subdivisions: frozenset[str]


async def fetch_reader_place(session: AsyncSession, *, lat: float, lon: float) -> ReaderPlace:
    rows = await fetch_rows(session, _RESOLVE, {"lat": lat, "lon": lon})
    return ReaderPlace(
        countries=frozenset(row["code"] for row in rows if row["kind"] == "country"),
        subdivisions=frozenset(row["code"] for row in rows if row["kind"] == "subdivision"),
    )
