"""`/locate`: the catalogs for a reader's place.

Matching a position to catalogs is not built yet. Until it is, every request gets the
recommended catalogs its restrictions allow, so a client can wire the call against real, valid
data. Language plays no part here, unlike the top-level feed.
"""

from typing import Any

from registry.domain.restrictions import NO_RESTRICTIONS, Restrictions, allows
from registry.rendering.locate_renderer import render_locate_results
from registry.repositories.protocols import CatalogReader


async def resolve_locate(
    reader: CatalogReader,
    *,
    lat: float | None,
    lon: float | None,
    base_url: str,
    restrictions: Restrictions = NO_RESTRICTIONS,
) -> dict[str, Any]:
    """The repository's order is kept: `created_at DESC, title`."""
    catalogs = [c for c in await reader.fetch_recommended_catalogs() if allows(c, restrictions)]
    return render_locate_results(
        catalogs, lat=lat, lon=lon, base_url=base_url, restrictions=restrictions
    )
