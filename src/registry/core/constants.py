"""Constants shared across layers. No logic, no imports from other layers."""

from typing import Final

#: A single catalog: the `/catalogs/{id}` response and every `self` link to one.
OPDS_CATALOG_MEDIA_TYPE: Final = "application/opds-catalog+json"

#: The registry's lists of catalogs: the top-level feed, `/search` and `/locate`, both the
#: responses and the links to them. One media type per JSON schema, so a client can tell a list
#: from a single catalog before reading the body.
OPDS_REGISTRY_MEDIA_TYPE: Final = "application/opds-registry+json"

#: An OPDS 2.0 feed: what a library's `catalog` link points at, checked by `restrict=opds`.
OPDS_JSON_MEDIA_TYPE: Final = "application/opds+json"

#: RFC 9457, the media type of every error response.
PROBLEM_JSON_MEDIA_TYPE: Final = "application/problem+json"

HEADER_REQUEST_ID: Final = "X-Request-Id"

#: Sent on every request the registry makes to a library's server: who is asking, and
#: where to read why. Honest rather than imitating a reader app.
OUTBOUND_USER_AGENT = "ThoriumCatalogRegistry/1.0 (+https://registry.thoriumreader.com)"
