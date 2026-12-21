"""`make boundaries` and the place lookup, on squares small enough to reason about.

Real Natural Earth shapes are checked against a loaded database by `make locate-check`; here the
shapes are invented, so every expected answer can be worked out by hand.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from registry.cli.boundaries import BoundarySource, load_boundaries
from registry.repositories.place_repository import ReaderPlace, fetch_reader_place

pytestmark = pytest.mark.integration


def square(lon: float, lat: float, size: float) -> dict[str, Any]:
    ring = [[lon, lat], [lon + size, lat], [lon + size, lat + size], [lon, lat + size], [lon, lat]]
    return {"type": "Polygon", "coordinates": [ring]}


def feature(country: str, code: str | None, geometry: dict[str, Any]) -> dict[str, Any]:
    return {"type": "Feature", "properties": {"c": country, "s": code}, "geometry": geometry}


def source(name: str) -> BoundarySource:
    return BoundarySource(name, "https://example.invalid", "", lambda p: (p["c"], p["s"]))


def write(path: Path, *features: dict[str, Any]) -> Path:
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}), "utf-8")
    return path


async def place(
    session: AsyncSession, lat: float, lon: float, nearby_metres: int = 0
) -> ReaderPlace:
    return await fetch_reader_place(session, lat=lat, lon=lon, nearby_metres=nearby_metres)


@pytest.fixture
async def france(db_session: AsyncSession, tmp_path: Path) -> None:
    """France as one square degree, Paris as a small square inside it."""
    countries = write(tmp_path / "countries.geojson", feature("FR", None, square(2.0, 48.0, 1.0)))
    regions = write(
        tmp_path / "regions.geojson",
        feature("FR", "FR-75C", square(2.3, 48.8, 0.1)),
        feature("FR", "FR-ZZZ", square(2.6, 48.2, 0.1)),  # a code our table does not hold
        feature("XX", None, square(10.0, 10.0, 1.0)),  # a country our table does not hold
    )
    await load_boundaries(db_session, source("test-countries"), countries)
    report = await load_boundaries(db_session, source("test-regions"), regions)
    assert report.loaded == 2
    assert dict(report.at_country_level) == {"FR-ZZZ": 1}
    assert dict(report.skipped) == {"XX": 1}


@pytest.mark.usefixtures("france")
async def test_a_point_takes_its_subdivision_and_every_ancestor(db_session: AsyncSession) -> None:
    found = await place(db_session, 48.85, 2.35)

    assert found == ReaderPlace(frozenset({"FR"}), frozenset({"FR-75C", "FR-IDF"}))


@pytest.mark.usefixtures("france")
async def test_a_subdivision_nearby_comes_with_its_parents(db_session: AsyncSession) -> None:
    """0.05° east of Paris at 48.85° N is 3.7 km: near it within 5 km, not within 2 km."""
    assert await place(db_session, 48.85, 2.45, 5_000) == ReaderPlace(
        frozenset({"FR"}), frozenset(), frozenset({"FR-75C", "FR-IDF"})
    )
    assert await place(db_session, 48.85, 2.45, 2_000) == ReaderPlace(
        frozenset({"FR"}), frozenset()
    )


@pytest.mark.usefixtures("france")
async def test_a_place_the_reader_is_in_is_not_also_near(db_session: AsyncSession) -> None:
    found = await place(db_session, 48.85, 2.35, 50_000)

    assert found == ReaderPlace(frozenset({"FR"}), frozenset({"FR-75C", "FR-IDF"}))


@pytest.mark.usefixtures("france")
async def test_a_region_we_cannot_name_still_gives_the_country(db_session: AsyncSession) -> None:
    assert await place(db_session, 48.25, 2.65) == ReaderPlace(frozenset({"FR"}), frozenset())


@pytest.mark.usefixtures("france")
@pytest.mark.parametrize(
    ("lat", "expected"),
    [
        pytest.param(49.09, frozenset({"FR"}), id="10-km-off-the-coast"),
        pytest.param(49.3, frozenset(), id="33-km-out-at-sea"),
    ],
)
async def test_the_coast_fallback_reaches_20_km_and_no_further(
    db_session: AsyncSession, lat: float, expected: frozenset[str]
) -> None:
    assert (await place(db_session, lat, 2.5)).countries == expected


async def test_the_coast_fallback_widens_east_and_west_towards_the_poles(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    """At 70° N a degree of longitude is 38 km, so 15 km east is 0.39°, past a 0.18° box."""
    norway = feature("NO", None, square(17.0, 69.5, 1.0))
    await load_boundaries(db_session, source("countries"), write(tmp_path / "n.geojson", norway))

    assert (await place(db_session, 70.0, 18.39)).countries == {"NO"}
    assert (await place(db_session, 70.0, 18.6)).countries == frozenset()  # 23 km out


async def test_near_reaches_across_a_pole(db_session: AsyncSession, tmp_path: Path) -> None:
    """At 89.9° N, a shape 150° of longitude away is 22 km away through the pole."""
    polar = feature("NO", None, square(120.0, 89.85, 0.05))
    await load_boundaries(db_session, source("countries"), write(tmp_path / "p.geojson", polar))

    assert (await place(db_session, 89.9, -90.0, 50_000)).near == {"NO"}


async def test_the_coast_fallback_looks_in_every_dataset(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    """Nine country pieces closer than the region must not crowd it out of the fallback."""
    pieces = [feature("FR", None, square(2.0 + i * 0.002, 48.0, 0.001)) for i in range(9)]
    await load_boundaries(db_session, source("countries"), write(tmp_path / "c.geojson", *pieces))
    region = feature("FR", "FR-75C", square(2.0, 48.08, 0.01))  # about 8 km north
    await load_boundaries(db_session, source("regions"), write(tmp_path / "r.geojson", region))

    found = await place(db_session, 48.01, 2.005)  # about 1 km from the pieces, in nothing

    assert found.subdivisions == {"FR-75C", "FR-IDF"}


async def test_reloading_a_dataset_replaces_only_its_own_rows(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    first = write(tmp_path / "a.geojson", feature("FR", None, square(2.0, 48.0, 1.0)))
    second = write(tmp_path / "b.geojson", feature("BE", None, square(4.0, 50.0, 1.0)))
    await load_boundaries(db_session, source("a"), first)
    await load_boundaries(db_session, source("b"), second)
    await load_boundaries(db_session, source("a"), first)

    rows = await db_session.execute(text("SELECT source, count(*) FROM boundaries GROUP BY 1"))
    assert dict(rows.all()) == {"a": 1, "b": 1}
