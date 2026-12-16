"""`boundaries`: load one boundary dataset into the `boundaries` table.

    python -m registry.cli boundaries natural-earth-admin0
    python -m registry.cli boundaries natural-earth-admin1 --file ./ne_10m_admin_1.geojson

Each dataset is a `BoundarySource`: where its GeoJSON is, its SHA-256, and how a feature's
properties name a country and a subdivision in our codes. Adding a dataset is adding one entry.

A load replaces that dataset's rows and nothing else, in one transaction, so a failed load leaves
the previous rows in place. Shapes are parsed, repaired and simplified by PostGIS, so no geometry
package is needed here. A shape whose country is not in `countries` is skipped; one whose
subdivision is not in `subdivisions` is kept at country level. Both are counted and printed, since
they are where a dataset and our ISO tables disagree.
"""

import argparse
import asyncio
import hashlib
import json
import re
import tempfile
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from registry.core.config import Settings
from registry.core.constants import OUTBOUND_USER_AGENT
from registry.core.errors import ValidationError
from registry.db.session import build_session_factory, create_database_engine

#: Shapes are cut into pieces of at most this many vertices, so a lookup reads a small piece of
#: Canada rather than all of it. Not simplified: simplifying shapes one by one opens gaps and
#: overlaps along the borders they share.
MAX_VERTICES = 256

_COUNTRY = re.compile(r"[A-Z]{2}")


def _renamed(country: str, pairs: str) -> dict[str, str]:
    """`"DS 02 KP 04"` → `{"PL-DS": "PL-02", "PL-KP": "PL-04"}`."""
    words = pairs.split()
    pairs_of = zip(words[::2], words[1::2], strict=True)
    return {f"{country}-{old}": f"{country}-{new}" for old, new in pairs_of}


#: Codes a dataset spells differently from our ISO 3166-2 table, for shapes that did not change.
#: Paris is a department in Natural Earth (`FR-75`) and a metropolitan collectivity in ISO; French
#: overseas departments, Poland, Czechia and Guatemala moved to new codes for the same areas.
#: Kazakhstan's three regions split in 2022, and Latvia, North Macedonia, Norway and Estonia
#: redrew theirs, so those stay at country level rather than take a code with different borders.
SUBDIVISION_ALIASES = {
    "FR-75": "FR-75C",
    **_renamed("FR", "GP 971 MQ 972 GF 973 RE 974 YT 976"),
    **_renamed(
        "PL",
        "DS 02 KP 04 LU 06 LB 08 LD 10 MA 12 MZ 14 OP 16 PK 18 PD 20 PM 22 SL 24 "
        "SK 26 WN 28 WP 30 ZP 32",
    ),
    **_renamed(
        "CZ", "PR 10 ST 20 JC 31 PL 32 KA 41 US 42 LI 51 KR 52 PA 53 VY 63 JM 64 OL 71 ZL 72 MO 80"
    ),
    **_renamed(
        "GT",
        "GU 01 PR 02 SA 03 CM 04 ES 05 SR 06 SO 07 TO 08 QZ 09 SU 10 RE 11 SM 12 "
        "HU 13 QC 14 BV 15 AV 16 PE 17 IZ 18 ZA 19 CQ 20 JA 21 JU 22",
    ),
    **_renamed(
        "KZ", "AKM 11 AKT 15 ATY 23 ZAP 27 ZHA 31 KUS 39 KZY 43 MAN 47 PAV 55 SEV 59 AST 71 ALA 75"
    ),
}


@dataclass(frozen=True, slots=True)
class BoundarySource:
    name: str
    url: str
    sha256: str
    #: A feature's properties → (country alpha-2, subdivision code), either `None` when unknown.
    codes: Callable[[dict[str, Any]], tuple[str | None, str | None]]


def _natural_earth_admin0(properties: dict[str, Any]) -> tuple[str | None, str | None]:
    # `ISO_A2` is -99 for France, Norway and Kosovo; the `_EH` column has their codes.
    code = properties.get("ISO_A2_EH")
    return (code if isinstance(code, str) and _COUNTRY.fullmatch(code) else None), None


def _natural_earth_admin1(properties: dict[str, Any]) -> tuple[str | None, str | None]:
    """Placeholder codes such as `MC-X01~` are passed on, so the load counts them as unmatched."""
    country = properties.get("iso_a2")
    code = properties.get("iso_3166_2")
    return (
        country if isinstance(country, str) and _COUNTRY.fullmatch(country) else None,
        SUBDIVISION_ALIASES.get(code, code) if isinstance(code, str) else None,
    )


_NATURAL_EARTH = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson"

SOURCES = {
    source.name: source
    for source in (
        BoundarySource(
            "natural-earth-admin0",
            f"{_NATURAL_EARTH}/ne_10m_admin_0_countries.geojson",
            "239eec57ac17f100a11e2536cffc56752c318b50ae765b0918ff7aab4ce8f255",
            _natural_earth_admin0,
        ),
        BoundarySource(
            "natural-earth-admin1",
            f"{_NATURAL_EARTH}/ne_10m_admin_1_states_provinces.geojson",
            "22d0e3ad85eb3e27f17cabf8ba2d50e554fbc27a87796ff891d958185da62fb5",
            _natural_earth_admin1,
        ),
    )
}


@dataclass(slots=True)
class LoadReport:
    loaded: int = 0
    pieces: int = 0
    at_country_level: Counter[str] = field(default_factory=Counter)
    skipped: Counter[str] = field(default_factory=Counter)


def download(source: BoundarySource, directory: Path) -> Path:
    """The dataset's file, checked against its SHA-256 before anything reads it."""
    target = directory / Path(source.url).name
    request = urllib.request.Request(source.url, headers={"User-Agent": OUTBOUND_USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            target.write_bytes(response.read())
    except OSError as error:
        # An `OSError` reaching the CLI reads as "cannot reach the database"; this is the download.
        raise ValidationError(f"Could not download {source.url}: {error}") from error
    return verify(target, source)


def verify(path: Path, source: BoundarySource) -> Path:
    """*path*, if its SHA-256 is the dataset's: a downloaded file and a local copy alike."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != source.sha256:
        raise ValidationError(f"{path} has SHA-256 {digest}, expected {source.sha256}")
    return path


def read_features(
    path: Path, source: BoundarySource
) -> Iterator[tuple[str | None, str | None, str]]:
    """(country, subdivision, geometry as GeoJSON text) for every feature with a geometry."""
    document = json.loads(path.read_text(encoding="utf-8"))
    for feature in document.get("features", ()):
        geometry = feature.get("geometry")
        if geometry:
            country, subdivision = source.codes(feature.get("properties") or {})
            yield country, subdivision, json.dumps(geometry)


#: One feature → one row per piece: repaired (`ST_MakeValid` can return lines or points beside the
#: polygons, which `ST_CollectionExtract` drops), then cut by `ST_Subdivide`.
_INSERT = text(
    "INSERT INTO boundaries (source, country_alpha2, subdivision_code, area) "
    "SELECT :source, :country, :subdivision, ST_Multi(piece) FROM ST_Subdivide("
    "ST_CollectionExtract(ST_MakeValid(ST_GeomFromGeoJSON(:geometry)), 3), :max_vertices"
    ") AS piece WHERE NOT ST_IsEmpty(piece)"
)


async def load_boundaries(session: AsyncSession, source: BoundarySource, path: Path) -> LoadReport:
    """Replace *source*'s rows with the features of *path*. The caller commits."""
    countries = set((await session.scalars(text("SELECT alpha2 FROM countries"))).all())
    subdivisions = set((await session.scalars(text("SELECT code FROM subdivisions"))).all())
    report = LoadReport()
    rows = []
    for country, code, geometry in read_features(path, source):
        if country not in countries:
            report.skipped[country or "no code"] += 1
            continue
        if code is not None and code not in subdivisions:
            report.at_country_level[code] += 1
        rows.append(
            {
                "source": source.name,
                "country": country,
                "subdivision": code if code in subdivisions else None,
                "geometry": geometry,
                "max_vertices": MAX_VERTICES,
            }
        )
    await session.execute(text("DELETE FROM boundaries WHERE source = :s"), {"s": source.name})
    if rows:
        await session.execute(_INSERT, rows)
    report.loaded = len(rows)
    report.pieces = (
        await session.scalar(
            text("SELECT count(*) FROM boundaries WHERE source = :s"), {"s": source.name}
        )
        or 0
    )
    return report


async def load_into_database(source: BoundarySource, path: Path, settings: Settings) -> LoadReport:
    engine = create_database_engine(settings)
    try:
        async with build_session_factory(engine)() as session:
            report = await load_boundaries(session, source, path)
            await session.commit()
    finally:
        await engine.dispose()
    return report


def main(argv: Sequence[str] = ()) -> int:
    parser = argparse.ArgumentParser(prog="boundaries", description=__doc__.splitlines()[0])
    parser.add_argument("source", choices=sorted(SOURCES))
    parser.add_argument("--file", type=Path, help="a local copy instead of downloading")
    arguments = parser.parse_args(argv)
    source = SOURCES[arguments.source]

    with tempfile.TemporaryDirectory() as directory:
        local = arguments.file
        path = verify(local, source) if local else download(source, Path(directory))
        report = asyncio.run(load_into_database(source, path, Settings()))

    print(f"{source.name}: {report.loaded} shapes loaded, as {report.pieces} pieces")
    if report.at_country_level:
        unmatched = report.at_country_level.total()
        print(f"  kept at country level, subdivision not in our table: {unmatched}")
        print("   ", ", ".join(sorted(report.at_country_level)))
    if report.skipped:
        print(f"  skipped, country not in our table: {report.skipped.total()}")
        print("   ", ", ".join(f"{code} ({n})" for code, n in sorted(report.skipped.items())))
    return 0
