"""The location results feed: catalogs ranked for a reader's place."""

from collections.abc import Sequence
from typing import Any
from urllib.parse import urlencode

from registry.core.constants import OPDS_REGISTRY_MEDIA_TYPE
from registry.domain.catalog_view import CatalogLike
from registry.domain.restrictions import NO_RESTRICTIONS, Restrictions
from registry.rendering.catalog_renderer import render_catalog

LOCATE_TITLE = "Catalogs for your location"


def build_locate_template_link(
    base_url: str, restrictions: Restrictions = NO_RESTRICTIONS
) -> dict[str, Any]:
    """The templated `locate` link, on the top-level feed and on every location results feed.

    RFC 6570 drops undefined variables, so a client without a position expands it to plain
    `/locate`. A restriction is fixed in the template, as on the `search` link."""
    restrict = restrictions.query_value
    template = (
        f"/locate?{urlencode({'restrict': restrict}, safe=',')}{{&lat,lon}}"
        if restrict
        else "/locate{?lat,lon}"
    )
    return {
        "href": f"{base_url.rstrip('/')}{template}",
        "type": OPDS_REGISTRY_MEDIA_TYPE,
        "rel": "locate",
        "templated": True,
    }


def render_locate_results(
    catalogs: Sequence[CatalogLike],
    *,
    lat: float | None,
    lon: float | None,
    base_url: str,
    restrictions: Restrictions = NO_RESTRICTIONS,
) -> dict[str, Any]:
    """Not paginated, like the top-level feed, so there is no `itemsPerPage`."""
    params: dict[str, str | float] = {}
    if restrictions.query_value:
        params["restrict"] = restrictions.query_value
    if lat is not None and lon is not None:
        params |= {"lat": lat, "lon": lon}
    query = f"?{urlencode(params, safe=',')}" if params else ""
    return {
        "metadata": {"title": LOCATE_TITLE, "numberOfItems": len(catalogs)},
        "links": [
            {
                "href": f"{base_url.rstrip('/')}/locate{query}",
                "type": OPDS_REGISTRY_MEDIA_TYPE,
                "rel": "self",
            },
            build_locate_template_link(base_url, restrictions),
        ],
        "catalogs": [render_catalog(catalog, base_url=base_url) for catalog in catalogs],
    }
