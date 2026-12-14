"""`GET /locate` over the real ASGI path: validation, links, and the body it answers with until a
position is matched to catalogs (every recommended catalog the restrictions allow)."""

import pytest
from httpx import AsyncClient

from registry.core.constants import OPDS_REGISTRY_MEDIA_TYPE
from tests.search_helpers import assert_valid_feed

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize(
    ("params", "self_href"),
    [
        ({}, "http://testserver/locate"),
        ({"lat": "48.85", "lon": "2.35"}, "http://testserver/locate?lat=48.85&lon=2.35"),
        ({"lat": "-90", "lon": "180"}, "http://testserver/locate?lat=-90.0&lon=180.0"),
        ({"restrict": "opds"}, "http://testserver/locate?restrict=opds"),
    ],
)
async def test_a_valid_request_is_a_valid_feed_of_the_recommended_catalogs(
    client: AsyncClient, seeded_catalogs: int, params: dict[str, str], self_href: str
) -> None:
    response = await client.get("/locate", params=params)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(OPDS_REGISTRY_MEDIA_TYPE)
    body = response.json()
    assert_valid_feed(body)
    links = {link["rel"]: link for link in body["links"]}
    assert links["self"] == {"href": self_href, "type": OPDS_REGISTRY_MEDIA_TYPE, "rel": "self"}
    assert links["locate"]["templated"] is True
    if "restrict" not in params:
        assert body["metadata"]["numberOfItems"] == seeded_catalogs == len(body["catalogs"])


async def test_language_does_not_filter_the_result(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    plain = (await client.get("/locate")).json()
    finnish = (await client.get("/locate", headers={"Accept-Language": "fi"})).json()

    assert finnish == plain


@pytest.mark.parametrize(
    "query",
    [
        "lat=48.85",
        "lon=2.35",
        "lat=&lon=",
        "lat=48.85&lon=",
        "lat=90.01&lon=0",
        "lat=0&lon=-180.01",
        "lat=nan&lon=0",
        "lat=0&lon=inf",
        "lat=abc&lon=0",
    ],
)
async def test_bad_coordinates_are_a_422(client: AsyncClient, query: str) -> None:
    response = await client.get(f"/locate?{query}")

    assert response.status_code == 422


async def test_the_feed_advertises_locate(client: AsyncClient, seeded_catalogs: int) -> None:
    feed = (await client.get("/")).json()
    locate = next(link for link in feed["links"] if link["rel"] == "locate")

    assert locate == {
        "href": "http://testserver/locate{?lat,lon}",
        "type": OPDS_REGISTRY_MEDIA_TYPE,
        "rel": "locate",
        "templated": True,
    }
