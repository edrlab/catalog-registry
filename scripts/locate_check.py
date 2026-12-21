"""Check that real places resolve to the right country and subdivisions, against a loaded database.

    make locate-check            # the database REGISTRY_DATABASE_URL names, read-only

Each case names a point and the codes it must resolve to (a subset: a point may also be in more),
and the codes it must be near, within the nearby distance setting. `None` means the point is at
sea or in no shape and must be in nothing. Read-only, so it is
safe on any database that has `make boundaries` loaded.
"""

import asyncio
import sys
from dataclasses import dataclass

from sqlalchemy import text

from registry.core.config import Settings
from registry.db.session import build_session_factory, create_database_engine
from registry.repositories.place_repository import ReaderPlace, fetch_reader_place

#: The near expectations below are written for this distance; a smaller setting skips them.
NEAR_EXPECTATIONS_METRES = 50_000


@dataclass(frozen=True, slots=True)
class Case:
    name: str
    lat: float
    lon: float
    #: Codes the place must include; `None` for a point that must resolve to nothing.
    expected: frozenset[str] | None
    near: frozenset[str] = frozenset()


def case(name: str, lat: float, lon: float, *codes: str, near: tuple[str, ...] = ()) -> Case:
    return Case(name, lat, lon, frozenset(codes) if codes else None, frozenset(near))


CASES = (
    # Europe: the plan's fixed points.
    case("Notre-Dame, Paris", 48.8534, 2.3488, "FR", "FR-75C", "FR-IDF"),
    case("Bobigny", 48.91, 2.44, "FR", "FR-93", "FR-IDF"),
    # Natural Earth draws Paris with 16 points, and it covers Montreuil: the department comes out as
    # FR-75C, not FR-93. Only the region is right, which is what this dataset can promise there.
    case("Montreuil", 48.8617, 2.4413, "FR", "FR-IDF"),
    case("Strasbourg", 48.5734, 7.7521, "FR", "FR-67", "FR-GES"),
    case("Lille", 50.6292, 3.0573, "FR", "FR-59", "FR-HDF"),
    case("Lyon", 45.764, 4.8357, "FR", "FR-69", "FR-ARA"),
    case("Brussels", 50.8503, 4.3517, "BE", "BE-BRU"),
    case("Liège", 50.6326, 5.5797, "BE", "BE-WAL"),
    case("Ghent", 51.0543, 3.7174, "BE", "BE-VLG"),
    # Near a border: Flanders and Belgium are about 10 km away.
    case("Dunkerque", 51.0343, 2.3768, "FR", "FR-59", "FR-HDF", near=("BE-VLG", "BE")),
    case("Geneva", 46.2044, 6.1432, "CH", "CH-GE"),
    case("Sion, Valais", 46.2331, 7.3606, "CH", "CH-VS"),
    case("Helsinki", 60.1699, 24.9384, "FI", "FI-18"),
    case("Westminster, London", 51.4975, -0.1357, "GB", "GB-WSM", "GB-ENG"),
    case("Monaco", 43.7384, 7.4246, "MC"),
    case("Andorra la Vella", 42.5063, 1.5218, "AD"),
    case("Vaduz", 47.141, 9.5209, "LI"),
    case("San Marino", 43.9424, 12.4578, "SM"),
    case("Venice", 45.4408, 12.3155, "IT"),
    # Coasts and islands, one per continent: the 20 km fallback.
    case("Mumbai", 19.076, 72.8777, "IN", "IN-MH"),
    case("Singapore", 1.2903, 103.852, "SG"),
    case("Hong Kong", 22.3193, 114.1694, "HK"),
    case("Miami Beach", 25.7907, -80.13, "US", "US-FL"),
    case("Cape Town", -33.9249, 18.4241, "ZA", "ZA-WC"),
    case("Rio de Janeiro", -22.9068, -43.1729, "BR", "BR-RJ"),
    case("Sydney", -33.8688, 151.2093, "AU", "AU-NSW"),
    # US capital and territories: their own codes.
    case("Washington DC", 38.8977, -77.0365, "US", "US-DC"),
    case("San Juan, Puerto Rico", 18.4655, -66.1057, "PR"),
    case("Hagåtña, Guam", 13.4757, 144.7489, "GU"),
    # Elsewhere.
    case("Montréal", 45.5017, -73.5673, "CA", "CA-QC"),
    case("Tokyo", 35.6762, 139.6503, "JP", "JP-13"),
    case("Nairobi", -1.2921, 36.8219, "KE"),
    case("Warsaw", 52.2297, 21.0122, "PL"),
    # At sea: nothing, so the reader gets global catalogs only.
    case("Mid-Atlantic", 30.0, -40.0),
    case("Bay of Biscay, 60 km out", 45.0, -2.2),
)


def describe(place: ReaderPlace) -> str:
    found = ", ".join(sorted(place.countries | place.subdivisions)) or "nothing"
    return f"{found}; near {', '.join(sorted(place.near))}" if place.near else found


async def run(settings: Settings) -> int:
    engine = create_database_engine(settings)
    nearby_metres = settings.locate_nearby_distance_km * 1000
    failures = 0
    try:
        async with build_session_factory(engine)() as session:
            await session.execute(text("SET TRANSACTION READ ONLY"))
            for item in CASES:
                place = await fetch_reader_place(
                    session, lat=item.lat, lon=item.lon, nearby_metres=nearby_metres
                )
                found = place.countries | place.subdivisions
                ok = not found if item.expected is None else item.expected <= found
                near_ok = nearby_metres < NEAR_EXPECTATIONS_METRES or item.near <= place.near
                ok = ok and near_ok
                failures += not ok
                expected = "nothing" if item.expected is None else ", ".join(sorted(item.expected))
                print(f"{'ok  ' if ok else 'FAIL'} {item.name:<28} {describe(place)}")
                if not ok:
                    near = f"; near {', '.join(sorted(item.near))}" if item.near else ""
                    print(f"     expected at least: {expected}{near}")
    finally:
        await engine.dispose()
    print(f"\n{len(CASES) - failures}/{len(CASES)} places resolved as expected")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run(Settings())))
