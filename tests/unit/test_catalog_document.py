"""The checks on one catalog document that the seed, `add` and the admin API share."""

import math
import uuid
from typing import Any

import pytest

from registry.cli.seed import (
    assert_document_is_consistent,
    assert_iso_codes_are_uppercase,
    resolve_catalog_id,
)
from registry.core.errors import ValidationError
from registry.domain.catalog_document import (
    build_catalog_id,
    build_document_problems,
    build_identity_href,
    build_point_problems,
)

HREF = "https://example.org/opds.json"
#: 2006 characters, 6020 bytes in UTF-8: over the href index's limit though under 2048 characters.
WIDE_HREF = "https://example.org/" + "漢" * 2000


def document(links: list[dict[str, Any]] | None = None, **metadata: Any) -> dict[str, Any]:
    return {
        "metadata": {"title": "T", "kind": ["public"]} | metadata,
        "links": links if links is not None else [{"rel": "catalog", "href": HREF}],
    }


def problems(doc: dict[str, Any]) -> list[tuple[tuple[str | int, ...], str]]:
    return [(problem.path, problem.message) for problem in build_document_problems(doc)]


def test_a_valid_document_has_no_problems() -> None:
    doc = document(
        [
            {"rel": "catalog", "href": HREF},
            {"rel": ["shelf", "start"], "href": "https://example.org/shelf"},
            {"rel": "search", "href": "https://example.org/s{?query}", "templated": True},
            {"rel": "icon", "href": HREF},
        ],
        country="BE",
        subdivisions=["BE-WAL"],
        supportedLanguages=["fr", "nl-BE"],
        publicationTypes=["ebook", "audiobook"],
    )

    assert problems(doc) == []


@pytest.mark.parametrize(
    ("doc", "expected"),
    [
        (document(country="be"), [(("metadata", "country"), "country 'be' should be 'BE'")]),
        (
            document(subdivisions=["BE-WAL", "Wallonia"]),
            [
                (
                    ("metadata", "subdivisions", 1),
                    "subdivisions 'Wallonia' is not a well-formed ISO code",
                )
            ],
        ),
        (
            document(kind=["public", "open", "public"]),
            [(("metadata", "kind", 2), "kind 'public' is listed twice")],
        ),
        (
            document(supportedLanguages=["pt-BR", "pt-br"]),
            [(("metadata", "supportedLanguages", 1), "language 'pt-br' is listed twice")],
        ),
        (
            document([{"rel": "icon", "href": HREF}]),
            [(("links",), "At least one catalog or shelf link is required")],
        ),
        (
            document([{"rel": "catalog", "href": "javascript:alert(1)"}]),
            [(("links", 0, "href"), "Must be an http or https URL")],
        ),
        (
            document([{"rel": "catalog", "href": WIDE_HREF}]),
            [(("links", 0, "href"), "The address is too long.")],
        ),
        (
            document([{"rel": "catalog", "href": "https://example.org/" + "a" * 2028}]),
            [],
        ),
        (
            document(city=" Liège "),
            [(("metadata", "city"), "Remove the spaces at the start or end.")],
        ),
        (
            document(city="A" * 101),
            [(("metadata", "city"), "Use at most 100 characters.")],
        ),
        (
            document(city="Liège "),
            [(("metadata", "city"), "Remove the spaces at the start or end.")],
        ),
        (
            document([{"rel": "catalog", "href": HREF, "templated": True}]),
            [(("links", 0, "templated"), "Only a search link can be templated")],
        ),
        (
            document([{"rel": "catalog", "href": HREF}, {"rel": "shelf", "href": HREF}]),
            [
                (
                    ("links", 1, "href"),
                    f"The shelf link and the catalog link cannot share the href {HREF}",
                )
            ],
        ),
        (
            document(
                [{"rel": "catalog", "href": HREF}, {"rel": "catalog", "href": HREF, "title": "x"}]
            ),
            [(("links", 1, "href"), f"A catalog link to {HREF} is listed twice")],
        ),
    ],
)
def test_each_problem_names_its_place(
    doc: dict[str, Any], expected: list[tuple[tuple[str | int, ...], str]]
) -> None:
    assert problems(doc) == expected


@pytest.mark.parametrize(
    "doc",
    [
        document(kind=["public", "public"]),
        document(supportedLanguages=["fr", "FR"]),
        document([{"rel": "catalog", "href": "ftp://example.org"}]),
        document([{"rel": "catalog", "href": HREF, "templated": True}]),
        document([{"rel": "catalog", "href": HREF}, {"rel": "shelf", "href": HREF}]),
        document([{"rel": "catalog", "href": WIDE_HREF}]),
        document(city="Paris 75"),
        document(city="Paris "),
    ],
)
def test_the_seed_refuses_what_the_admin_api_refuses(doc: dict[str, Any]) -> None:
    """One rule set: every consistency problem the admin API reports stops the seed, with the
    same sentence, before anything reaches the database."""
    with pytest.raises(ValidationError) as raised:
        assert_document_is_consistent(doc)

    for _, message in problems(doc):
        assert message in str(raised.value)


def test_the_seed_still_explains_an_iso_code_in_one_sentence() -> None:
    with pytest.raises(
        ValidationError, match=r"T has invalid ISO codes: country 'be' should be 'BE'\."
    ):
        assert_iso_codes_are_uppercase(document(country="be"))


def test_the_admin_api_and_the_seed_derive_the_same_id() -> None:
    doc = document([{"rel": "shelf", "href": "https://x"}, {"rel": "catalog", "href": HREF}])

    assert build_identity_href(doc) == HREF
    assert build_catalog_id(HREF) == uuid.uuid5(uuid.NAMESPACE_URL, HREF)
    assert resolve_catalog_id(doc, HREF) == build_catalog_id(HREF)


CONTACT_PROBLEM = (
    "Must be an http or https URL, mailto: with one email address,"
    " or tel: with an international number such as tel:+33123456789"
)


@pytest.mark.parametrize(
    "href",
    [
        "https://example.org/contact",
        "mailto:library@example.org",
        "MAILTO:first.last@library.example.be",
        "tel:+33123456789",
        "tel:+32-2-519-53-11",
        "tel:+1(202)707.5000",
    ],
)
def test_a_contact_link_is_a_web_page_an_email_or_a_phone(href: str) -> None:
    doc = document([{"rel": "catalog", "href": HREF}, {"rel": "contact", "href": href}])

    assert problems(doc) == []


@pytest.mark.parametrize(
    "href",
    [
        "mailto:library",
        "mailto:a@example.org,b@example.org",
        "mailto:a,b@example.org",
        "mailto:a;b@example.org",
        "mailto:library@example.org;",
        "mailto:library@example.org?subject=Hi",
        "mailto:",
        "tel:0123456789",
        "tel:+33",
        "tel:+1234567890123456",
        "tel:+33 1 23 45 67 89",
        "tel:+33123456789;ext=1",
        "javascript:alert(1)",
        "sms:+33123456789",
    ],
)
def test_a_contact_link_refuses_anything_else(href: str) -> None:
    doc = document([{"rel": "catalog", "href": HREF}, {"rel": "contact", "href": href}])

    assert problems(doc) == [(("links", 1, "href"), CONTACT_PROBLEM)]


@pytest.mark.parametrize(
    "link",
    [
        {"rel": "help", "href": "mailto:library@example.org"},
        {"rel": "register", "href": "tel:+33123456789"},
        {"rel": ["contact", "help"], "href": "mailto:library@example.org"},
    ],
)
def test_only_a_contact_link_may_be_an_email_or_a_phone(link: dict[str, Any]) -> None:
    doc = document([{"rel": "catalog", "href": HREF}, link])

    assert problems(doc) == [(("links", 1, "href"), "Must be an http or https URL")]


PARIS = {"latitude": 48.8534, "longitude": 2.3488}


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"coverage": "local"}, [(("metadata", "point"), "A local catalog needs a point.")]),
        (
            {"coverage": "global", "point": PARIS},
            [(("metadata", "point"), "A global catalog cannot have a point. Remove the point.")],
        ),
        ({"coverage": "local", "point": PARIS}, []),
        ({"coverage": "global"}, []),
        ({"coverage": "subdivisions"}, []),
        ({"coverage": "subdivisions", "point": PARIS}, []),
        ({"coverage": "country"}, []),
        ({"coverage": "country", "point": PARIS}, []),
        ({}, []),
        ({"point": PARIS}, []),
    ],
)
def test_a_local_catalog_needs_a_point_and_a_global_one_cannot_have_it(
    metadata: dict[str, Any], expected: list[tuple[tuple[str | int, ...], str]]
) -> None:
    found = [(p.path, p.message) for p in build_point_problems(metadata)]

    assert found == expected


@pytest.mark.parametrize(
    ("point", "field"),
    [
        pytest.param({"latitude": math.nan, "longitude": 0}, "latitude", id="nan"),
        pytest.param({"latitude": 0, "longitude": math.inf}, "longitude", id="inf"),
        pytest.param({"latitude": -math.inf, "longitude": 0}, "latitude", id="minus-inf"),
        pytest.param({"latitude": 90.01, "longitude": 0}, "latitude", id="latitude-over"),
        pytest.param({"latitude": 0, "longitude": -180.01}, "longitude", id="longitude-under"),
        pytest.param({"longitude": 0}, "latitude", id="no-latitude"),
        pytest.param({"latitude": 0}, "longitude", id="no-longitude"),
        pytest.param({"latitude": "48.8", "longitude": 0}, "latitude", id="a-string"),
    ],
)
def test_a_coordinate_is_a_finite_number_in_range(point: dict[str, Any], field: str) -> None:
    found = build_point_problems({"coverage": "local", "point": point})

    assert [p.path for p in found] == [("metadata", "point", field)]
