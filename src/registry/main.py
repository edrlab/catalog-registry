"""Application factory, lifespan, and wiring. No business logic lives here.

This is the composition root: the one place that knows both the `CatalogReader` protocol the
service depends on and the SQLAlchemy repository that satisfies it. Routes reach it through
`app.state`, which is what keeps `api` free of any import from `repositories`.

A factory rather than a module-level ``app``: tests need to build an app with different
settings, and a module-level instance makes that impossible without import tricks.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from fastapi import FastAPI

from registry.api.compression import CompressionMiddleware, configure_client_log
from registry.api.exception_handlers import register_exception_handlers
from registry.api.middleware import PublicCorsMiddleware, ResponseHeadersMiddleware
from registry.api.routes import admin, catalogs, dev, feed, health, locate, search
from registry.core.config import Settings
from registry.db.session import (
    build_read_engine,
    build_session_factory,
    check_database_connection,
    create_database_engine,
)
from registry.network.icon_worker import (
    fetch_catalog_icon,
    persist_catalog_icon,
    remove_catalog_icon,
)
from registry.network.safe_client import SafeHttpClient
from registry.repositories.actor_repository import ActorRepository
from registry.repositories.admin_repository import AdminCatalogWriter, AdminRepository
from registry.repositories.catalog_repository import (
    READ_CONNECTION_SETTINGS,
    CatalogRepository,
)
from registry.repositories.catalog_rows import guard_write_timeouts
from registry.repositories.search_repository import (
    SEARCH_CONNECTION_SETTINGS,
    CatalogSearchRepository,
)
from registry.services.admin_identity import build_jwks_key_resolver

#: Feed checks one instance runs at once; more answer 429 `checks-busy`.
FEED_CHECK_SLOTS = 4


def bind_admin_stores(app: FastAPI) -> None:
    """The admin API's stores. Its reads share the catalog read pool; a login and a catalog change
    are writes, so they take the main engine. Each looks the factory up when opened, so a test that
    rebinds `session_factory` or `write_session_factory` after startup is followed."""

    @asynccontextmanager
    async def open_admin_reader() -> AsyncIterator[AdminRepository]:
        async with app.state.session_factory() as session:
            yield AdminRepository(session)

    @asynccontextmanager
    async def open_admin_writer() -> AsyncIterator[AdminCatalogWriter]:
        async with app.state.write_session_factory() as session:
            with guard_write_timeouts():
                yield AdminCatalogWriter(session)

    @asynccontextmanager
    async def open_actor_store() -> AsyncIterator[ActorRepository]:
        async with app.state.write_session_factory() as session:
            with guard_write_timeouts():
                yield ActorRepository(session)

    app.state.open_admin_reader = open_admin_reader
    #: Feed checks request URLs editors type: one client per check, through `network/`,
    #: and at most `FEED_CHECK_SLOTS` at once per instance.
    app.state.open_feed_fetcher = SafeHttpClient
    app.state.feed_check_slots = asyncio.Semaphore(FEED_CHECK_SLOTS)
    app.state.open_admin_writer = open_admin_writer
    app.state.open_actor_store = open_actor_store


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_database_engine(resolved)
        app.state.settings = resolved
        app.state.engine = engine
        # The feed and one catalog are reads: their own pool, read-only, with a timeout.
        read_engine = build_read_engine(resolved, READ_CONNECTION_SETTINGS)
        app.state.read_engine = read_engine
        app.state.session_factory = build_session_factory(read_engine)
        app.state.check_database_connection = partial(check_database_connection, engine)

        @asynccontextmanager
        async def open_catalog_reader() -> AsyncIterator[CatalogRepository]:
            """One session per request, closed when the request ends."""
            async with app.state.session_factory() as session:
                yield CatalogRepository(session)

        app.state.open_catalog_reader = open_catalog_reader

        # Search has its own pool: the timeout, read-only mode and typo threshold ride on its
        # connections, and nothing of that reaches the feed or the importers.
        search_engine = build_read_engine(resolved, SEARCH_CONNECTION_SETTINGS)
        app.state.search_engine = search_engine
        app.state.search_session_factory = build_session_factory(search_engine)

        @asynccontextmanager
        async def open_catalog_searcher() -> AsyncIterator[CatalogSearchRepository]:
            async with app.state.search_session_factory() as session:
                yield CatalogSearchRepository(session)

        app.state.open_catalog_searcher = open_catalog_searcher

        app.state.write_session_factory = build_session_factory(engine)
        bind_admin_stores(app)
        app.state.persist_catalog_icon = partial(persist_catalog_icon, resolved)
        app.state.fetch_catalog_icon = fetch_catalog_icon
        app.state.remove_catalog_icon = partial(remove_catalog_icon, resolved)
        # None when no issuer is configured: a token then cannot be checked and is a 401.
        app.state.resolve_admin_key = (
            build_jwks_key_resolver(resolved.admin_jwks_url) if resolved.admin_jwks_url else None
        )
        yield
        await search_engine.dispose()
        await read_engine.dispose()
        await engine.dispose()

    # No trailing-slash redirects: Starlette builds them from the request's Host and scheme, which
    # behind a proxy is plain http and whatever host the caller sent. `/search/` is a 404 instead.
    app = FastAPI(
        title="OPDS Catalog Registry", version="0.1.0", lifespan=lifespan, redirect_slashes=False
    )
    # Innermost, so it compresses the finished body and the others see the final headers. Chooses
    # `br`, `gzip` or nothing from the client's `Accept-Encoding` and logs who asked.
    configure_client_log()
    app.add_middleware(CompressionMiddleware)
    # Public data, and browser-based readers are a legitimate
    # consumer. Read methods only, no credentials: `*` with credentials is what turns a public
    # read into a session-riding write. `/admin` is excluded: it is never called from a browser.
    app.add_middleware(
        PublicCorsMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "HEAD", "OPTIONS"],
        allow_credentials=False,
    )
    app.add_middleware(ResponseHeadersMiddleware)
    register_exception_handlers(app)
    app.include_router(feed.router)
    app.include_router(catalogs.router)
    app.include_router(search.router)
    app.include_router(locate.router)
    app.include_router(health.router)
    # The admin routes are described in the schema only locally; deployed, /openapi.json is public.
    app.include_router(admin.router, include_in_schema=resolved.environment == "local")
    # The console page and its simulator read only what the registry already serves publicly, so
    # they are mounted everywhere.
    app.include_router(dev.router)
    if resolved.environment == "local":
        # Reading a library's own feed makes the server request a URL a visitor names, so it is
        # never mounted in a deployed environment. Imported here so no other environment loads it.
        from registry.api.routes import dev_fetch  # noqa: PLC0415

        app.include_router(dev_fetch.router)
    return app
