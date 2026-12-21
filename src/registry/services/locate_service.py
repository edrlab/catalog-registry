"""`/locate`: the catalogs for a reader's place, ranked by the repository in one statement.

With coordinates: catalogs near the point, then those covering its subdivisions and the ones
nearby, its country and the ones nearby, and the world. Without: global catalogs only, since there
is no place to rank by. Language plays no part here, unlike the top-level feed. Catalogs that
declared no coverage never appear.
"""

from typing import Any, Final

from registry.domain.restrictions import NO_RESTRICTIONS, Restrictions
from registry.rendering.locate_renderer import render_locate_results
from registry.repositories.protocols import CatalogLocator

#: Like the top-level feed, `/locate` does not paginate; this bounds the answer.
LOCATE_CAP: Final = 100


async def resolve_locate(
    locator: CatalogLocator,
    *,
    lat: float | None,
    lon: float | None,
    max_distance_km: int,
    nearby_distance_km: int,
    base_url: str,
    restrictions: Restrictions = NO_RESTRICTIONS,
) -> dict[str, Any]:
    catalogs = await locator.fetch_located_catalogs(
        lat=lat,
        lon=lon,
        near_metres=max_distance_km * 1000,
        nearby_metres=nearby_distance_km * 1000,
        restrictions=restrictions,
        cap=LOCATE_CAP,
    )
    return render_locate_results(
        catalogs, lat=lat, lon=lon, base_url=base_url, restrictions=restrictions
    )
