"""How each boundary dataset's properties become our codes. Pure: no download, no database."""

from pathlib import Path

import pytest

from registry.cli.boundaries import SOURCES, SUBDIVISION_ALIASES, verify
from registry.core.errors import ValidationError

ADMIN0 = SOURCES["natural-earth-admin0"].codes
ADMIN1 = SOURCES["natural-earth-admin1"].codes


@pytest.mark.parametrize(
    ("properties", "expected"),
    [
        pytest.param({"ISO_A2": "-99", "ISO_A2_EH": "FR"}, ("FR", None), id="france-is-minus-99"),
        pytest.param({"ISO_A2": "BE", "ISO_A2_EH": "BE"}, ("BE", None), id="plain"),
        pytest.param({"ISO_A2": "-99", "ISO_A2_EH": "-99"}, (None, None), id="no-country"),
        pytest.param({}, (None, None), id="no-properties"),
    ],
)
def test_a_country_shape_takes_the_corrected_code(
    properties: dict[str, str], expected: tuple[str | None, str | None]
) -> None:
    assert ADMIN0(properties) == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        pytest.param("BE-BRU", "BE-BRU", id="unchanged"),
        pytest.param("FR-75", "FR-75C", id="paris"),
        pytest.param("FR-RE", "FR-974", id="overseas"),
        pytest.param("PL-DS", "PL-02", id="renamed"),
        pytest.param("MC-X01~", "MC-X01~", id="placeholder-passed-on-to-be-counted"),
    ],
)
def test_a_region_takes_our_code(code: str, expected: str) -> None:
    assert ADMIN1({"iso_a2": code[:2], "iso_3166_2": code}) == (code[:2], expected)


def test_an_alias_never_points_at_another_country() -> None:
    assert all(old[:3] == new[:3] for old, new in SUBDIVISION_ALIASES.items())


def test_a_local_file_must_be_the_pinned_one(tmp_path: Path) -> None:
    copy = tmp_path / "countries.geojson"
    copy.write_text("{}", encoding="utf-8")

    with pytest.raises(ValidationError, match="SHA-256"):
        verify(copy, SOURCES["natural-earth-admin0"])
