"""`GET /locate`: catalogs for the reader's place, given as WGS84 `lat` and `lon`.

Both coordinates or neither: a client without a position sends plain `/locate`. One alone, an
empty value, a value out of range, NaN or infinity is the public API's usual 422. Nothing here
logs the coordinates.
"""

from fastapi import APIRouter, Query, Request
from fastapi.exceptions import RequestValidationError

from registry.api.responses import OPDSFeedResponse
from registry.domain.restrictions import RESTRICT_PATTERN, parse_restrictions
from registry.schemas.feed import FeedResponse
from registry.services.locate_service import resolve_locate

router = APIRouter(tags=["locate"])


@router.head("/locate", include_in_schema=False)
@router.get(
    "/locate",
    response_model=FeedResponse,
    response_class=OPDSFeedResponse,
    response_model_exclude_none=True,
    summary="The catalogs for a place, most local first",
)
async def read_locate_results(
    request: Request,
    lat: float | None = Query(default=None, ge=-90, le=90, allow_inf_nan=False),
    lon: float | None = Query(default=None, ge=-180, le=180, allow_inf_nan=False),
    restrict: str | None = Query(default=None, pattern=RESTRICT_PATTERN),
) -> OPDSFeedResponse:
    if (lat is None) != (lon is None):
        missing = "lon" if lon is None else "lat"
        raise RequestValidationError(
            [
                {
                    "type": "missing",
                    "loc": ("query", missing),
                    "msg": "lat and lon are given together or not at all",
                    "input": None,
                }
            ]
        )
    async with request.app.state.open_catalog_reader() as reader:
        results = await resolve_locate(
            reader,
            lat=lat,
            lon=lon,
            max_distance_km=request.app.state.settings.locate_max_distance_km,
            nearby_distance_km=request.app.state.settings.locate_nearby_distance_km,
            base_url=request.app.state.settings.base_url,
            restrictions=parse_restrictions(restrict),
        )
    return OPDSFeedResponse(content=results)
