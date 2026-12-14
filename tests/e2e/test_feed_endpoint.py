"""The feed endpoint, over the real ASGI path.

The seed set is built to demonstrate `Accept-Language` filtering:

| Catalog | Declares | Covers |
|---|---|---|
| Project Gutenberg | nothing | unscoped, never filtered out, trails every language match |
| Librivox | nothing | a second unscoped catalog, so the bucket's own order is visible |
| Standard Ebooks | `en` | a single-language catalog |
| Ebooks libres et gratuits | `fr` | a second, so preference order is visible |

This is the project's seed file, not a fixture written for these tests, so it constrains what
can be asserted here. Specificity tie-breaks and multi-language catalogs need rows it does not
contain; those live in `tests/unit/test_feed_service.py`, against a fake built per rule.

A catalog declaring nothing has made no claim to contradict, so it is kept for every request.
"""

import json

import pytest
from httpx import AsyncClient

from registry.api.responses import OPDSResponse
from registry.core.constants import OPDS_CATALOG_MEDIA_TYPE, OPDS_REGISTRY_MEDIA_TYPE
from registry.schemas.feed import FeedResponse
from tests.conftest import SEED_FILE, SEED_TITLES_IN_FILE_ORDER

pytestmark = pytest.mark.e2e

#: Scoped to no language, so never filtered out, but sorts **below** every language-scoped
#: catalog that matched whatever was asked for. In the seed file's order, which the seed
#: turns into `created_at` order.
UNSCOPED = ["Project Gutenberg", "Librivox"]


async def titles(client: AsyncClient, header: str | None = None) -> list[str]:
    headers = {"Accept-Language": header} if header is not None else {}
    response = await client.get("/", headers=headers)
    return [catalog["metadata"]["title"] for catalog in response.json()["catalogs"]]


async def test_the_feed_returns_200_with_no_headers(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    assert (await client.get("/")).status_code == 200


async def test_the_content_type_is_the_opds_media_type(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    response = await client.get("/")

    assert response.headers["content-type"].startswith(OPDS_REGISTRY_MEDIA_TYPE)


async def test_no_accept_language_returns_only_the_catalogs_with_no_language(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    """The client stated no language, so it is not shown catalogs in languages it never named."""
    assert await titles(client) == UNSCOPED


async def test_italian_finds_the_italian_catalog_and_the_unscoped_ones(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    assert await titles(client, "it") == ["Liber Liber", *UNSCOPED]


async def test_a_language_bucket_keeps_the_seed_file_order(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    """Within one language, position in `data/recommended.json` is the order, top to bottom.

    The French catalogs are listed in a deliberate order. Rather than encode that
    list here, this reads the order out of the file, so the file stays the single place it is
    stated and reordering it is what changes the feed.
    """
    seed = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    french = [
        catalog["metadata"]["title"]
        for catalog in seed["catalogs"]
        if "fr" in catalog["metadata"].get("supportedLanguages", [])
    ]

    assert await titles(client, "fr") == [*french, *UNSCOPED]


async def test_english_keeps_the_english_catalog(client: AsyncClient, seeded_catalogs: int) -> None:
    assert await titles(client, "en") == ["Standard Ebooks", *UNSCOPED]


async def test_a_language_no_catalog_declares_keeps_only_the_unscoped_ones(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    """The English catalog drops. The two that declare nothing stay, because they have made
    no claim to contradict."""
    assert await titles(client, "ja") == UNSCOPED


async def test_a_regional_range_reaches_a_plain_tag(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    """`en-GB` in the header against `en` in the data.

    A reader asking for a regional variant and being shown nothing is the failure this
    guards against, and it needs both RFC 4647 procedures rather than either alone.
    """
    assert await titles(client, "en-GB") == ["Standard Ebooks", *UNSCOPED]


async def test_rejecting_a_language_excludes_it(client: AsyncClient, seeded_catalogs: int) -> None:
    """`q=0` is "not acceptable", and it must not read as "no preference stated"."""
    assert await titles(client, "en;q=0") == UNSCOPED
    assert await titles(client, "*;q=0") == UNSCOPED


async def test_a_malformed_header_returns_200_like_no_header(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    response = await client.get("/", headers={"Accept-Language": ";;;,,,"})

    assert response.status_code == 200
    assert [c["metadata"]["title"] for c in response.json()["catalogs"]] == UNSCOPED


async def test_a_wildcard_still_returns_everything(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    """`*` states that any language will do, which is not the same as stating nothing."""
    assert sorted(await titles(client, "*")) == sorted(SEED_TITLES_IN_FILE_ORDER)


async def test_no_recommended_catalogs_returns_an_empty_list(client: AsyncClient) -> None:
    response = await client.get("/")

    assert response.status_code == 200
    assert response.json()["catalogs"] == []
    assert response.json()["metadata"]["numberOfItems"] == 0


async def test_no_internal_field_appears_in_any_response(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    """Asserted by key absence rather than by eye."""
    internal = {
        "id",
        "status",
        "recommended",
        "submitter_name",
        "submitter_email",
        "created_at",
        "updated_at",
        "published_at",
    }

    for catalog in (await client.get("/")).json()["catalogs"]:
        assert not internal & set(catalog["metadata"])
        assert not internal & set(catalog)


async def test_coverage_is_omitted_when_it_was_never_declared(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    """Emitting `global` here would assert worldwide reach nobody claimed.

    No catalog in the seed declares coverage, so this asserts absence everywhere. A seed row
    that did declare it would make this a stronger test; `tests/integration/test_seed.py`
    covers the declared case directly against the column.
    """
    for catalog in (await client.get("/")).json()["catalogs"]:
        assert "coverage" not in catalog["metadata"]


async def test_color_is_always_emitted(client: AsyncClient, seeded_catalogs: int) -> None:
    """The seed data writes even the default `"color": "gray"` explicitly, so it is emitted."""
    for catalog in (await client.get("/")).json()["catalogs"]:
        assert catalog["metadata"]["color"]


async def test_two_identical_requests_produce_byte_identical_bodies(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    """Fails if any collection is emitted without being sorted first."""
    first = await client.get("/", headers={"Accept-Language": "fr, en"})
    second = await client.get("/", headers={"Accept-Language": "fr, en"})

    assert first.content == second.content


async def test_every_catalog_carries_a_synthesised_self_link_first(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    """No seed record has a `self` link; the registry builds them."""
    for catalog in (await client.get("/")).json()["catalogs"]:
        self_link = catalog["links"][0]
        assert self_link["rel"] == "self"
        assert self_link["href"].startswith("http://testserver/catalogs/")
        assert self_link["type"] == OPDS_CATALOG_MEDIA_TYPE


@pytest.mark.parametrize("header", ["fr;q=0, *", "it, fr;q=0, *;q=0.1"])
async def test_a_wildcard_does_not_bring_back_a_refused_language(
    client: AsyncClient, seeded_catalogs: int, header: str
) -> None:
    """RFC 9110 §12.5.4: `*` stands for the languages no other range names, refused ones too."""
    seed = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    french = {
        catalog["metadata"]["title"]
        for catalog in seed["catalogs"]
        if "fr" in catalog["metadata"].get("supportedLanguages", [])
    }

    served = await titles(client, header)

    assert sorted(served) == sorted(set(SEED_TITLES_IN_FILE_ORDER) - french)


@pytest.mark.parametrize("header", [None, "fr, en", "*"])
async def test_the_body_is_exactly_what_the_response_model_would_send(
    client: AsyncClient, seeded_catalogs: int, header: str | None
) -> None:
    """The handler skips the model, so the model in the OpenAPI document must still match."""
    headers = {"Accept-Language": header} if header is not None else {}
    response = await client.get("/", headers=headers)

    dumped = FeedResponse.model_validate(response.json()).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    assert response.content == OPDSResponse(content=dumped).body


async def test_head_answers_like_get_without_a_body(
    client: AsyncClient, seeded_catalogs: int
) -> None:
    """RFC 9110 §9.3.2. Identity, so the length is comparable with the uncompressed GET."""
    headers = {"Accept-Language": "*", "Accept-Encoding": "identity"}
    get = await client.get("/", headers=headers)
    head = await client.head("/", headers=headers)

    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["content-type"] == get.headers["content-type"]
    assert head.headers["content-length"] == get.headers["content-length"]
    assert head.headers["vary"] == get.headers["vary"]
