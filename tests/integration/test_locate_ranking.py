"""`/locate`'s ranking, on invented squares: France with Paris (FR-75C) and Seine-Saint-Denis
(FR-93) inside it, Belgium beside it, and for the nearby tiers a French-Belgian border. Distances
run along a meridian, where a degree of latitude is about 111.1 km at this latitude; the tests keep
2 km clear of the 100 km edge so they do not depend on the spheroid."""

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from registry.cli.boundaries import load_boundaries
from registry.cli.seed import import_catalog_document
from registry.domain.restrictions import NO_RESTRICTIONS, Restrictions
from registry.repositories.catalog_repository import CatalogRepository
from tests.integration.test_boundaries import feature, source, square, write

pytestmark = pytest.mark.integration

KM = 1 / 111.1  # degrees of latitude

#: A reader in Seine-Saint-Denis.
LAT, LON = 48.85, 2.45

Add = Callable[..., Awaitable[None]]


@pytest.fixture(autouse=True)
async def shapes(db_session: AsyncSession, tmp_path: Path) -> None:
    countries = write(
        tmp_path / "countries.geojson",
        feature("FR", None, square(2.0, 48.0, 1.0)),
        feature("BE", None, square(4.0, 50.0, 1.0)),
    )
    regions = write(
        tmp_path / "regions.geojson",
        feature("FR", "FR-75C", square(2.3, 48.8, 0.1)),
        feature("FR", "FR-93", square(2.4, 48.8, 0.1)),
    )
    await load_boundaries(db_session, source("test-countries"), countries)
    await load_boundaries(db_session, source("test-regions"), regions)


@pytest.fixture
async def add(db_session: AsyncSession) -> Add:
    async def add_catalog(
        title: str,
        coverage: str | None = None,
        *,
        kind: str = "public",
        at_km: float | None = None,
        **metadata: Any,
    ) -> None:
        meta: dict[str, Any] = {"title": title, "kind": [kind], **metadata}
        if coverage:
            meta["coverage"] = coverage
        if at_km is not None:
            meta["point"] = {"latitude": LAT + at_km * KM, "longitude": LON}
        href = f"https://example.org/{title.replace(' ', '-')}"
        await import_catalog_document(
            db_session,
            {"metadata": meta, "links": [{"href": href, "rel": "catalog"}]},
            recommended=False,
        )
        await db_session.commit()

    return add_catalog


async def located(
    session: AsyncSession,
    lat: float | None = LAT,
    lon: float | None = LON,
    *,
    restrictions: Restrictions = NO_RESTRICTIONS,
    cap: int = 100,
    nearby_metres: int = 50_000,
) -> list[str]:
    found = await CatalogRepository(session).fetch_located_catalogs(
        lat=lat,
        lon=lon,
        near_metres=100_000,
        nearby_metres=nearby_metres,
        restrictions=restrictions,
        cap=cap,
    )
    return [c.title for c in found]


async def test_a_nearby_point_ranks_by_distance_whatever_the_coverage(
    db_session: AsyncSession, add: Add
) -> None:
    await add("Local 50 km", "local", at_km=50, country="FR")
    await add("Region 7 km", "subdivisions", at_km=7, country="FR", subdivisions=["FR-IDF"])

    assert await located(db_session) == ["Region 7 km", "Local 50 km"]


async def test_the_point_radius_is_100_km(db_session: AsyncSession, add: Add) -> None:
    await add("Local 98 km", "local", at_km=98, country="FR")
    await add("Local 102 km", "local", at_km=102, country="FR")

    assert await located(db_session) == ["Local 98 km"]


async def test_a_department_ranks_above_its_region(db_session: AsyncSession, add: Add) -> None:
    await add("A region", "subdivisions", country="FR", subdivisions=["FR-IDF"])
    await add("Z department", "subdivisions", country="FR", subdivisions=["FR-93"])

    assert await located(db_session) == ["Z department", "A region"]


async def test_nearby_catalogs_at_one_distance_order_by_title_not_depth(
    db_session: AsyncSession, add: Add
) -> None:
    """Depth orders the region tier only: two points as close are tied, and the title decides."""
    await add("Z department", "subdivisions", at_km=7, country="FR", subdivisions=["FR-93"])
    await add("A region", "subdivisions", at_km=7, country="FR", subdivisions=["FR-IDF"])

    assert await located(db_session) == ["A region", "Z department"]


async def test_a_subdivision_the_reader_is_not_in_is_not_returned(
    db_session: AsyncSession, add: Add
) -> None:
    await add("Seine-Saint-Denis", "subdivisions", country="FR", subdivisions=["FR-93"])

    assert await located(db_session, 48.1, 2.1) == []  # in France, in neither square
    assert await located(db_session) == ["Seine-Saint-Denis"]


async def test_tiers_follow_each_other_and_a_catalog_appears_once(
    db_session: AsyncSession, add: Add
) -> None:
    await add("Global", "global")
    await add("Country", "country", country="FR")
    await add("Department", "subdivisions", country="FR", subdivisions=["FR-93"])
    await add("Both", "subdivisions", at_km=10, country="FR", subdivisions=["FR-93"])
    await add("No coverage", country="FR", subdivisions=["FR-93"])

    assert await located(db_session) == ["Both", "Department", "Country", "Global"]


async def test_a_national_catalog_with_a_point_reaches_a_neighbouring_country(
    db_session: AsyncSession, add: Add
) -> None:
    point = {"latitude": 49.6, "longitude": 4.5}  # in France's neighbour, 50 km from the reader
    await add("French, near the border", "country", country="FR", point=point)

    assert await located(db_session, 50.05, 4.5) == ["French, near the border"]
    assert await located(db_session, 50.95, 4.5) == []  # 150 km away, and not in France


@pytest.fixture
async def border(db_session: AsyncSession, tmp_path: Path) -> None:
    """Nord (FR-59) with Pas-de-Calais below it and West Flanders (BE-VWV) to its east, 0.3° each.

    A reader at (50.95, 2.2) is in Nord, 7 km from West Flanders (0.1° of longitude at that
    latitude) and 17 km from Pas-de-Calais (0.15° of latitude).
    """
    shapes = write(
        tmp_path / "border.geojson",
        feature("FR", "FR-59", square(2.0, 50.8, 0.3)),
        feature("FR", "FR-62", square(2.0, 50.5, 0.3)),
        feature("BE", "BE-VWV", square(2.3, 50.8, 0.3)),
    )
    await load_boundaries(db_session, source("test-border"), shapes)


@pytest.fixture
async def border_catalogs(add: Add, border: None) -> None:
    await add("Global", "global")
    await add("Belgium", "country", country="BE")
    await add("France", "country", country="FR")
    await add("Flanders", "subdivisions", country="BE", subdivisions=["BE-VLG"])
    await add("Pas-de-Calais", "subdivisions", country="FR", subdivisions=["FR-62"])
    await add("Hauts-de-France", "subdivisions", country="FR", subdivisions=["FR-HDF"])
    await add("Nord", "subdivisions", country="FR", subdivisions=["FR-59"])


@pytest.mark.usefixtures("border_catalogs")
async def test_regions_and_countries_nearby_follow_the_readers_own(
    db_session: AsyncSession,
) -> None:
    """Own regions, nearby regions nearest first, own country, nearby countries, the world."""
    assert await located(db_session, 50.95, 2.2) == [
        "Nord",
        "Hauts-de-France",
        "Flanders",
        "Pas-de-Calais",
        "France",
        "Belgium",
        "Global",
    ]


@pytest.mark.usefixtures("border_catalogs")
async def test_nearby_stops_at_the_distance_setting(db_session: AsyncSession) -> None:
    assert await located(db_session, 50.95, 2.2, nearby_metres=10_000) == [
        "Nord",
        "Hauts-de-France",
        "Flanders",
        "France",
        "Belgium",
        "Global",
    ]
    assert await located(db_session, 50.95, 2.2, nearby_metres=0) == [
        "Nord",
        "Hauts-de-France",
        "France",
        "Global",
    ]


async def test_without_coordinates_or_off_the_coast_only_global_catalogs_come(
    db_session: AsyncSession, add: Add
) -> None:
    await add("Global", "global")
    await add("Country", "country", country="FR")
    await add("Department", "subdivisions", country="FR", subdivisions=["FR-93"])

    assert await located(db_session, None, None) == ["Global"]
    assert await located(db_session, 49.5, 2.5) == ["Global"]  # 55 km north of France
    # 33 km north of France and 44 km from Seine-Saint-Denis: both are near.
    assert await located(db_session, 49.3, 2.5) == ["Department", "Country", "Global"]


async def test_drafts_are_left_out_and_unrecommended_catalogs_are_not(
    db_session: AsyncSession, add: Add
) -> None:
    await add("Published", "global")
    await add("Draft", "global")
    await db_session.execute(
        text("UPDATE catalogs SET status = 'draft', published_at = NULL WHERE title = 'Draft'")
    )
    await db_session.commit()

    assert await located(db_session) == ["Published"]


async def test_the_cap_counts_only_the_catalogs_a_restriction_allows(
    db_session: AsyncSession, add: Add
) -> None:
    await add("Open, near", "local", kind="open", at_km=1, country="FR")
    await add("Global", "global")

    assert await located(db_session, cap=1) == ["Open, near"]
    assert await located(db_session, restrictions=Restrictions(no_open=True), cap=1) == ["Global"]
