"""`GET /search`. The concrete searcher is wired in `main.py` and reached through `app.state`."""

from fastapi import APIRouter, Query, Request

from registry.api.responses import OPDSFeedResponse
from registry.domain.restrictions import RESTRICT_PATTERN, parse_restrictions
from registry.domain.search_query import MAX_PAGE
from registry.schemas.feed import FeedResponse
from registry.services.search_service import resolve_search

router = APIRouter(tags=["search"])


@router.head("/search", include_in_schema=False)
@router.get(
    "/search",
    response_model=FeedResponse,
    response_class=OPDSFeedResponse,
    response_model_exclude_none=True,
    summary="Search the catalogs, 50 per page",
)
async def read_search_results(
    request: Request,
    query: str | None = None,
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    restrict: str | None = Query(default=None, pattern=RESTRICT_PATTERN),
) -> OPDSFeedResponse:
    results = await resolve_search(
        request.app.state.open_catalog_searcher,
        query=query,
        page=page,
        base_url=request.app.state.settings.base_url,
        restrictions=parse_restrictions(restrict),
    )
    return OPDSFeedResponse(content=results)
