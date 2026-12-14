"""`GET /`, the top-level feed.

The concrete repository is wired in `main.py`, the composition root, and reached through
`app.state`. `api` importing `repositories` is a boundary violation the architecture test
fails on.
"""

from fastapi import APIRouter, Header, Query, Request

from registry.api.responses import OPDSFeedResponse
from registry.domain.restrictions import RESTRICT_PATTERN, parse_restrictions
from registry.schemas.feed import FeedResponse
from registry.services.feed_service import resolve_top_level_feed

router = APIRouter(tags=["feed"])


@router.head("/", include_in_schema=False)
@router.get(
    "/",
    response_model=FeedResponse,
    response_class=OPDSFeedResponse,
    response_model_exclude_none=True,
    summary="The recommended catalogs, filtered by Accept-Language",
)
async def read_top_level_feed(
    request: Request,
    accept_language: str | None = Header(default=None),
    restrict: str | None = Query(default=None, pattern=RESTRICT_PATTERN),
) -> OPDSFeedResponse:
    async with request.app.state.open_catalog_reader() as reader:
        feed = await resolve_top_level_feed(
            reader,
            accept_language=accept_language,
            base_url=request.app.state.settings.base_url,
            restrictions=parse_restrictions(restrict),
        )
    return OPDSFeedResponse(content=feed)
