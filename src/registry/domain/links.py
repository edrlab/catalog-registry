"""Link ordering. Pure. Stdlib only.

Ordering is computed from `rel` rather than stored, so it cannot drift from the spec the
moment the spec changes. The renderer dispatches through this map rather than an if/elif
chain: adding a rel means adding a dict entry, not editing a function.
"""

from collections.abc import Callable, Sequence
from types import MappingProxyType

from registry.domain.enums import LinkRel

#: Most useful to a client first: where to browse, then where their own shelf is, then how
#: to search and sign in, then the decorative and alternate representations.
LINK_REL_PRIORITY = MappingProxyType(
    {
        LinkRel.SELF: 0,
        LinkRel.CATALOG: 1,
        LinkRel.SHELF: 2,
        LinkRel.SEARCH: 3,
        LinkRel.AUTHENTICATE: 4,
        LinkRel.PROFILE: 5,
        LinkRel.ALTERNATE: 6,
        LinkRel.ICON: 7,
        LinkRel.REGISTER: 8,
        LinkRel.HELP: 9,
        LinkRel.CONTACT: 10,
    }
)


#: The rels a catalog is recognised by across re-seeds: where to browse, or where the reader's
#: own shelf is. Defined once here because `cli/seed.py` resolves it from the document and
#: `repositories/catalog_repository.py` matches on it in SQL, and the two must not drift.
IDENTITY_RELS = (LinkRel.CATALOG, LinkRel.SHELF)


def match_stored_icon(href: str, *, base: str | None, catalog_id: str) -> bool:
    """*href* is *catalog_id*'s own file in the registry's icon storage (`<base>/<id>-icon.png`),
    whatever its `?v=`. Another catalog's file is not: deleting that one must not count as this
    catalog losing its icon, nor this catalog's cleanup delete it."""
    if not base:
        return False
    return href.split("?", 1)[0] == f"{base.rstrip('/')}/{catalog_id}-icon.png"


def order_links[T](
    links: Sequence[T], *, rel_of: Callable[[T], LinkRel], then_by: Callable[[T], str]
) -> tuple[T, ...]:
    """Sort on `LINK_REL_PRIORITY`, then on `then_by` (the href).

    Two links sharing a rel would otherwise keep their input order, which is whatever order the
    database returned them in: undefined, and different between paths. Sorting them makes the same
    catalog give the same document by every path and on every run.
    """
    return tuple(sorted(links, key=lambda link: (LINK_REL_PRIORITY[rel_of(link)], then_by(link))))
