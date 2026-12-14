"""upgrade head, downgrade to the v0.1 head, upgrade head: the same schema and the same rows.

Runs in a scratch database created for the test and dropped after it, on the same server as
the shared test database, never in it: a downgrade in the shared one would break every other
test running against it. The two catalog data files are seeded first, so the round trip is also
checked against real rows: the downgrade must leave them alone and the second upgrade must
rebuild all of `catalog_search` from them.
"""

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)

from registry.cli.seed import import_feed_document, seed_catalogs
from tests.conftest import LIBRARIES_FILE, REPO_ROOT, SEED_FILE
from tests.search_helpers import ALL_TITLES

pytestmark = pytest.mark.integration

V01_HEAD = "b41f7c9ade52"

#: One query per kind of object the migrations create. Ordered, so two snapshots compare equal.
SCHEMA_QUERIES = {
    "columns": (
        "SELECT table_name, column_name, data_type, is_nullable, column_default "
        "FROM information_schema.columns WHERE table_schema = 'public' "
        "AND table_name <> 'alembic_version' ORDER BY 1, ordinal_position"
    ),
    "indexes": (
        "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' "
        "ORDER BY 1, 2"
    ),
    "constraints": (
        "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE connamespace = 'public'::regnamespace ORDER BY 1, 2"
    ),
    "triggers": (
        "SELECT tgrelid::regclass::text, tgname, pg_get_triggerdef(oid) FROM pg_trigger "
        "WHERE NOT tgisinternal ORDER BY 1, 2"
    ),
    "functions": (
        "SELECT p.proname, pg_get_functiondef(p.oid) FROM pg_proc p "
        "WHERE p.pronamespace = 'public'::regnamespace "
        "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') "
        "ORDER BY 1"
    ),
    "search_configuration": (
        "SELECT m.maptokentype, m.mapseqno, m.mapdict::regdictionary::text "
        "FROM pg_ts_config_map m JOIN pg_ts_config c ON c.oid = m.mapcfg "
        "WHERE c.cfgname = 'registry_simple' ORDER BY 2, 3"
    ),
    "extensions": "SELECT extname FROM pg_extension ORDER BY 1",
    "tables": "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1",
}

DATA_QUERIES = {
    "catalog_search": "SELECT * FROM catalog_search ORDER BY 1",
    "catalogs": "SELECT id, title FROM catalogs ORDER BY 1",
    "country_languages": "SELECT * FROM country_languages ORDER BY 1, 2",
    "country_names": "SELECT * FROM country_names ORDER BY 1, 2, 3",
    "subdivision_names": "SELECT * FROM subdivision_names ORDER BY 1, 2, 3",
    "country_subdivision_types": "SELECT * FROM country_subdivision_types ORDER BY 1, 2",
    "subdivisions": (
        "SELECT code, country_alpha2, parent_code, subdivision_type FROM subdivisions ORDER BY 1"
    ),
}


def alembic(url: str, *arguments: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        env={**os.environ, "REGISTRY_DATABASE_URL": url},
    )


async def snapshot(
    engine: AsyncEngine, queries: dict[str, str]
) -> dict[str, list[tuple[object, ...]]]:
    async with engine.connect() as connection:
        return {
            name: [tuple(row) for row in await connection.execute(text(query))]
            for name, query in queries.items()
        }


@pytest.fixture
async def scratch_url(migrated_database: str) -> AsyncIterator[str]:
    """A throwaway database on the test server, named for what it is, dropped afterwards."""
    name = f"registry_roundtrip_test_{uuid.uuid4().hex[:8]}"
    admin = create_async_engine(migrated_database, isolation_level="AUTOCOMMIT")
    try:
        try:
            async with admin.connect() as connection:
                await connection.execute(text(f'CREATE DATABASE "{name}"'))
        except ProgrammingError:
            pytest.skip("the test database user cannot CREATE DATABASE")
        try:
            yield (
                make_url(migrated_database).set(database=name).render_as_string(hide_password=False)
            )
        finally:
            async with admin.connect() as connection:
                await connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        await admin.dispose()


async def test_upgrade_downgrade_upgrade_leaves_the_schema_and_the_search_rows_identical(
    scratch_url: str,
) -> None:
    alembic(scratch_url, "upgrade", "head")
    engine = create_async_engine(scratch_url)
    try:
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        async with session_factory() as session:
            await seed_catalogs(session, SEED_FILE)
            await seed_catalogs(session, LIBRARIES_FILE, recommended=False)
            await session.commit()
        schema_before = await snapshot(engine, SCHEMA_QUERIES)
        data_before = await snapshot(engine, DATA_QUERIES)
        assert len(data_before["catalog_search"]) == len(ALL_TITLES) == 12

        alembic(scratch_url, "downgrade", V01_HEAD)

        schema_down = await snapshot(engine, SCHEMA_QUERIES)
        assert "catalog_search" not in {row[0] for row in schema_down["tables"]}
        assert {row[0] for row in schema_down["functions"]}.isdisjoint(
            {"fold", "refresh_catalog_search", "registry_query", "registry_tinql"}
        )
        async with engine.connect() as connection:
            # The downgrade never touches v0 rows.
            assert await connection.scalar(text("SELECT count(*) FROM catalogs")) == len(ALL_TITLES)

        alembic(scratch_url, "upgrade", "head")

        assert await snapshot(engine, SCHEMA_QUERIES) == schema_before
        assert await snapshot(engine, DATA_QUERIES) == data_before
    finally:
        await engine.dispose()


async def test_a_round_trip_loses_the_parent_of_a_used_subdivision_whose_parent_is_unused(
    scratch_url: str,
) -> None:
    """A known limit, asserted so it cannot change unnoticed.

    The full-subdivisions downgrade keeps every subdivision a catalog uses and deletes the rest,
    so a used department whose region nobody uses (FR-69 under FR-ARA) loses its parent. The
    upgrade then inserts the region again but skips the department, which already exists, so its
    parent stays empty. The data files use only top-level codes, which is why the round trip above
    compares equal. Migrations are never edited once merged; a later migration restoring the
    parents is the fix, and this test then changes to expect FR-ARA.
    """
    parent = "SELECT parent_code FROM subdivisions WHERE code = 'FR-69'"
    alembic(scratch_url, "upgrade", "head")
    engine = create_async_engine(scratch_url)
    try:
        feed = {
            "metadata": {"title": "Nested"},
            "catalogs": [
                {
                    "metadata": {
                        "title": "Rhône Library",
                        "kind": ["public"],
                        "country": "FR",
                        "subdivisions": ["FR-69"],
                    },
                    "links": [{"href": "https://library.example/rhone.opds2", "rel": "catalog"}],
                }
            ],
        }
        async with async_sessionmaker(engine)() as session:
            await import_feed_document(session, feed, source="test")
            await session.commit()
        async with engine.connect() as connection:
            assert await connection.scalar(text(parent)) == "FR-ARA"

        alembic(scratch_url, "downgrade", V01_HEAD)
        alembic(scratch_url, "upgrade", "head")

        async with engine.connect() as connection:
            assert await connection.scalar(text(parent)) is None
            region = "SELECT count(*) FROM subdivisions WHERE code = 'FR-ARA'"
            assert await connection.scalar(text(region)) == 1
    finally:
        await engine.dispose()


async def test_the_status_migration_keeps_every_reader_s_view_and_downgrades_safely(
    scratch_url: str,
) -> None:
    """`active` becomes `published` and `suggested` becomes `draft`, so no public reader sees a
    change. The downgrade never makes a catalog more visible: `unpublished` and `archived` have no
    old value and land on `suggested`, the hidden one."""
    before_statuses = "6d2a91c5e7b3"
    alembic(scratch_url, "upgrade", before_statuses)
    engine = create_async_engine(scratch_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO catalogs (id, title, status, published_at, recommended) VALUES "
                    "(gen_random_uuid(), 'Was active', 'active', now(), true), "
                    "(gen_random_uuid(), 'Was suggested', 'suggested', NULL, false)"
                )
            )

        alembic(scratch_url, "upgrade", "head")
        async with engine.connect() as connection:
            migrated = {
                row[0]: row[1]
                for row in await connection.execute(
                    text("SELECT title, status::text FROM catalogs ORDER BY title")
                )
            }
            versions = [
                tuple(row)
                for row in await connection.execute(text("SELECT DISTINCT version FROM catalogs"))
            ]
        assert migrated == {"Was active": "published", "Was suggested": "draft"}
        assert versions == [(1,)]

        async with engine.begin() as connection:
            await connection.execute(
                text("UPDATE catalogs SET status = 'archived' WHERE title = 'Was active'")
            )
            await connection.execute(
                text("UPDATE catalogs SET status = 'unpublished' WHERE title = 'Was suggested'")
            )

        alembic(scratch_url, "downgrade", before_statuses)
        async with engine.connect() as connection:
            downgraded = {
                row[0]: row[1]
                for row in await connection.execute(
                    text("SELECT title, status::text FROM catalogs ORDER BY title")
                )
            }
            searchable = (
                await connection.execute(text("SELECT count(*) FROM catalog_search"))
            ).scalar()
        assert downgraded == {"Was active": "suggested", "Was suggested": "suggested"}
        assert searchable == 0
    finally:
        await engine.dispose()


TIN = "d4b8e2f61a90"


def revisions_after(base: str) -> list[str]:
    """Every revision after *base* up to the head, oldest first: a new migration joins the walk."""
    script = ScriptDirectory.from_config(Config(str(REPO_ROOT / "alembic.ini")))
    return [r.revision for r in script.iterate_revisions("heads", base)][::-1]


async def test_each_step_after_tin_downgrades_to_exactly_what_it_upgraded_from(
    scratch_url: str,
) -> None:
    """A step's downgrade must restore exactly what its upgrade found, so each is checked on its
    own: one up, one down, compare."""
    steps = revisions_after(TIN)
    assert steps[:2] == ["06d8bef33737", "e16d69989d0d"]
    # Seeded at the head, then stepped down: the seed writes through today's models, which name
    # columns an older revision does not have.
    alembic(scratch_url, "upgrade", "head")
    engine = create_async_engine(scratch_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            await seed_catalogs(session, SEED_FILE)
            await seed_catalogs(session, LIBRARIES_FILE, recommended=False)
            # Read differently by the two versions of the OPDS flag, so its rebuilds show.
            feed = {
                "metadata": {"title": "Tabbed"},
                "catalogs": [
                    {
                        "metadata": {"title": "Tabbed type", "kind": ["public"]},
                        "links": [
                            {
                                "href": "https://tabbed.example/opds",
                                "rel": "catalog",
                                "type": "application/opds+json\t; charset=utf-8",
                            }
                        ],
                    }
                ],
            }
            await import_feed_document(session, feed, source="test")
            await session.commit()
        alembic(scratch_url, "downgrade", TIN)

        for after in steps:
            schema_before = await snapshot(engine, SCHEMA_QUERIES)
            data_before = await snapshot(engine, DATA_QUERIES)

            alembic(scratch_url, "upgrade", after)
            assert (
                await snapshot(engine, SCHEMA_QUERIES),
                await snapshot(engine, DATA_QUERIES),
            ) != (
                schema_before,
                data_before,
            ), f"{after} changed nothing this test can see"
            alembic(scratch_url, "downgrade", "-1")

            assert await snapshot(engine, SCHEMA_QUERIES) == schema_before, f"{after} down"
            assert await snapshot(engine, DATA_QUERIES) == data_before, f"{after} down"
            alembic(scratch_url, "upgrade", after)
    finally:
        await engine.dispose()


async def test_the_drop_of_the_old_search_removes_exactly_its_two_objects(
    scratch_url: str,
) -> None:
    """`06d8bef33737` drops `registry_query()` and `registry_simple`; `fold()`, `unaccent` and
    `pg_trgm` stay. Its downgrade gives `registry_query()` back working, on the old analyzer."""
    alembic(scratch_url, "upgrade", "06d8bef33737")
    engine = create_async_engine(scratch_url)
    try:
        up = await snapshot(engine, SCHEMA_QUERIES)
        functions = {row[0] for row in up["functions"]}
        assert "registry_query" not in functions
        assert {"fold", "refresh_catalog_search", "registry_tinql"} <= functions
        assert up["search_configuration"] == []
        assert {"pg_trgm", "unaccent", "tin"} <= {row[0] for row in up["extensions"]}

        alembic(scratch_url, "downgrade", "-1")

        async with engine.connect() as connection:
            query = await connection.scalar(
                text("SELECT public.registry_query(ARRAY['Bibliothèque'], ARRAY['Zürich'])::text")
            )
        assert query == "'bibliotheque' & !'zurich'"
    finally:
        await engine.dispose()
