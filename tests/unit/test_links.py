"""Link ordering and validation."""

import pytest

from registry.domain.enums import LinkRel
from registry.domain.links import LINK_REL_PRIORITY, match_stored_icon, order_links

pytestmark = pytest.mark.unit


class Stub:
    def __init__(self, rel: LinkRel, tag: str) -> None:
        self.rel = rel
        self.tag = tag


def rel_of(link: Stub) -> LinkRel:
    return link.rel


def test_every_link_rel_has_a_priority() -> None:
    """A rel added to the enum without a priority is a KeyError at render time."""
    assert set(LINK_REL_PRIORITY) == set(LinkRel)


def test_self_sorts_first_however_it_arrives() -> None:
    links = [Stub(LinkRel.ALTERNATE, "a"), Stub(LinkRel.CATALOG, "c"), Stub(LinkRel.SELF, "s")]

    ordered = order_links(links, rel_of=rel_of, then_by=lambda link: link.tag)

    assert [link.tag for link in ordered] == ["s", "c", "a"]


def test_links_sharing_a_rel_are_ordered_by_then_by_whatever_order_they_arrive_in() -> None:
    """The database returns them in no promised order, and two paths return them differently."""
    links = [Stub(LinkRel.ALTERNATE, tag) for tag in ("c", "a", "b")]

    for arrival in (links, links[::-1], [links[1], links[2], links[0]]):
        ordered = order_links(arrival, rel_of=rel_of, then_by=lambda link: link.tag)
        assert [link.tag for link in ordered] == ["a", "b", "c"]


def test_the_rel_priority_outranks_then_by() -> None:
    links = [Stub(LinkRel.ALTERNATE, "a"), Stub(LinkRel.CATALOG, "z"), Stub(LinkRel.SELF, "m")]

    ordered = order_links(links, rel_of=rel_of, then_by=lambda link: link.tag)

    assert [link.tag for link in ordered] == ["m", "z", "a"]


OWN = "11111111-1111-4111-8111-111111111111"


@pytest.mark.parametrize(
    ("href", "base", "expected"),
    [
        (f"https://icons.example.org/{OWN}-icon.png?v=a-1", "https://icons.example.org", True),
        (f"https://icons.example.org/{OWN}-icon.png", "https://icons.example.org/", True),
        (
            "https://icons.example.org/22222222-2222-4222-8222-222222222222-icon.png",
            "https://icons.example.org",
            False,
        ),
        (f"https://library.example.org/{OWN}-icon.png", "https://icons.example.org", False),
        (f"https://icons.example.org/{OWN}-icon.png", None, False),
    ],
    ids=["own-file", "base-with-slash", "another-catalogs-file", "another-host", "not-configured"],
)
def test_match_stored_icon_only_the_catalogs_own_file(
    href: str, base: str | None, expected: bool
) -> None:
    assert match_stored_icon(href, base=base, catalog_id=OWN) is expected
