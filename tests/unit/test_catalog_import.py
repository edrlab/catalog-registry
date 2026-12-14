"""The pure half of `registry.cli.add`, no network, no database."""

import argparse
import sys

import pytest

from registry.cli.__main__ import COMMANDS
from registry.cli.__main__ import main as cli_main
from registry.cli.add import (
    build_catalog_document,
    download_feed_document,
    normalise_remote_rel,
    parse_point,
)
from registry.core.errors import ValidationError
from registry.domain.enums import LinkRel

pytestmark = pytest.mark.unit

FEED_URL = "https://example.org/v1/api/opds"

OPDS_FEED = {
    "metadata": {"title": "Example Library", "numberOfItems": 0},
    "links": [
        {"href": "https://example.org/v1/api/opds?limit=50", "rel": "self"},
        {
            "href": "https://example.org/v1/api/opds/search{?query}",
            "rel": "search",
            "type": "application/opds+json",
            "templated": True,
        },
        {"href": "https://example.org/v1/api/shelf", "rel": "http://opds-spec.org/shelf"},
        {"href": "https://example.org/v1/api/opds?offset=50", "rel": "next"},
    ],
}


@pytest.mark.parametrize(
    ("rel", "expected"),
    [
        ("http://opds-spec.org/shelf", LinkRel.SHELF),  # OPDS 1.2 §6.1, the only alias
        ("shelf", LinkRel.SHELF),
        (["next", "search"], LinkRel.SEARCH),  # arrays are legal in link.schema.json
        ("self", None),  # , the registry synthesises its own
        ("catalog", None),  # supplied by the operator, never trusted from the feed
        ("next", None),
        # Defined by OPDS 1.2 §6.1 alongside `shelf`, and still not ours: the registry's
        # vocabulary is the fixed set of relations it maps, not everything the specifications name.
        ("http://opds-spec.org/subscriptions", None),
        # No generic prefix rule, this must not become `icon`.
        ("http://opds-spec.org/image", None),
        (None, None),
    ],
)
def test_remote_rels_map_onto_the_registry_vocabulary(
    rel: object, expected: LinkRel | None
) -> None:
    assert normalise_remote_rel(rel) is expected


FEED_STUB = {"metadata": {"title": "Stub Library"}, "links": []}


def test_the_operators_url_becomes_the_catalog_link() -> None:
    document = build_catalog_document(OPDS_FEED, FEED_URL, kind=["public"])

    catalog_links = [link for link in document["links"] if link["rel"] == "catalog"]
    assert catalog_links == [{"href": FEED_URL, "type": "application/opds+json", "rel": "catalog"}]
    # The feed's own `self` and paging links are not the registry's business.
    assert {link["rel"] for link in document["links"]} == {"catalog", "search", "shelf"}
    assert document["metadata"]["title"] == "Example Library"


def test_templated_survives_and_empty_editorial_fields_are_dropped() -> None:
    document = build_catalog_document(
        OPDS_FEED, FEED_URL, kind=["public"], color=None, supportedLanguages=[]
    )

    search = next(link for link in document["links"] if link["rel"] == "search")
    assert search["templated"] is True
    # `additionalProperties: false` on metadata means a null is not merely useless, it is
    # invalid, so absent flags must not become keys. No `identifier` either: the import derives
    # `catalogs.id` from the feed URL, so generating one here would only discard information.
    assert set(document["metadata"]) == {"title", "kind"}


def test_a_feed_without_a_title_is_refused() -> None:
    with pytest.raises(ValidationError, match="nothing to name it"):
        build_catalog_document({"metadata": {}, "links": []}, FEED_URL, kind=["public"])


def test_a_deliberate_error_is_printed_as_a_message(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`make add` on a bad URL should say what is wrong, not print a stack trace."""
    monkeypatch.setattr(
        sys, "argv", ["registry.cli", "add", "file:///etc/passwd", "--kind", "open"]
    )

    assert cli_main() == 1
    assert "Only http and https addresses" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        pytest.param(["--country", "be"], "country 'be' should be 'BE'", id="country"),
        pytest.param(
            ["--country", "BE", "--subdivision", "be-wal"],
            "subdivisions 'be-wal' should be 'BE-WAL'",
            id="subdivision",
        ),
    ],
)
@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "real-run"])
def test_add_refuses_lowercase_codes_with_a_readable_message(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    flags: list[str],
    expected: str,
    dry_run: bool,
) -> None:
    """`make add --country be` used to say `'be' does not match '^[A-Z]{2}$'`: a regex, not advice.

    Checked before `--dry-run` prints anything, so a preview cannot show a document the real run
    would then reject, and before the schema, so the message says what to type. The real run has to
    fail before it reaches the database, which is why no database is set up here.
    """
    monkeypatch.setattr("registry.cli.add.download_feed_document", lambda _url: FEED_STUB)
    argv = ["registry.cli", "add", "https://library.example/opds", "--kind", "public", *flags]
    monkeypatch.setattr(sys, "argv", [*argv, *(["--dry-run"] if dry_run else [])])

    assert cli_main() == 1

    captured = capsys.readouterr()
    assert expected in captured.err
    assert captured.out == ""


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        pytest.param(["--point", "91,0"], "Use a number from -90 to 90", id="out-of-range"),
        pytest.param(["--coverage", "local"], "A local catalog needs a point", id="local"),
        pytest.param(
            ["--coverage", "global", "--point", "1,2"], "cannot have a point", id="global"
        ),
    ],
)
def test_a_dry_run_refuses_a_point_the_import_would_refuse(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    flags: list[str],
    expected: str,
) -> None:
    monkeypatch.setattr("registry.cli.add.download_feed_document", lambda _url: FEED_STUB)
    argv = ["registry.cli", "add", "https://library.example/opds", "--kind", "public", *flags]
    monkeypatch.setattr(sys, "argv", [*argv, "--dry-run"])

    assert cli_main() == 1

    captured = capsys.readouterr()
    assert expected in captured.err
    assert captured.out == ""


def test_an_unreachable_database_explains_itself(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commonest failure is that the stack is down, which a traceback does not say."""
    monkeypatch.setattr(sys, "argv", ["registry.cli", "seed"])

    def refuse(_arguments: object) -> int:
        raise ConnectionRefusedError(61, "Connection refused")

    monkeypatch.setitem(COMMANDS, "seed", refuse)

    assert cli_main() == 1
    reported = capsys.readouterr().err
    assert "Cannot reach the database" in reported
    assert "make up" in reported


def test_a_malformed_link_entry_does_not_crash_the_import() -> None:
    """`links: [null]` is valid JSON, and a remote document is untrusted."""
    feed = {
        "metadata": {"title": "Broken Links"},
        "links": [None, "not an object", {"href": "https://example.org/s", "rel": "shelf"}],
    }

    document = build_catalog_document(feed, FEED_URL, kind=["public"])

    assert {link["rel"] for link in document["links"]} == {"catalog", "shelf"}


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data",  # the cloud metadata service
        "http://127.0.0.1:8000/opds",
        "http://10.0.0.5/opds",
        "http://192.168.1.1/opds",
        "http://[::1]/opds",
        "ftp://example.org/passwd",
    ],
)
def test_a_non_public_address_is_refused_before_any_request(url: str) -> None:
    """A catalog readers cannot reach is not a catalog, and this is the SSRF shape. The shared
    client's own tests cover redirects and rebinding (`tests/unit/test_safe_client.py`)."""
    with pytest.raises(ValidationError, match="could not fetch"):
        download_feed_document(url)


def test_relative_feed_links_are_made_absolute() -> None:
    feed = {"metadata": {"title": "T"}, "links": [{"href": "/shelf", "rel": "shelf"}]}

    document = build_catalog_document(feed, FEED_URL, kind=["public"])

    assert {"href": "https://example.org/shelf", "rel": "shelf"} in document["links"]


def test_a_point_is_latitude_then_longitude() -> None:
    assert parse_point("48.8534,2.3488") == {"latitude": 48.8534, "longitude": 2.3488}


@pytest.mark.parametrize("value", ["48.85", "a,b", "1,2,3"])
def test_a_point_without_two_numbers_is_refused(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        parse_point(value)
