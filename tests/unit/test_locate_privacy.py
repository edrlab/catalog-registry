"""A reader's position is never stored: no log line, whatever the answer, may hold it."""

import logging
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from registry.api.admin_log import configure_admin_log
from registry.api.compression import configure_client_log
from registry.core.config import Settings
from registry.main import create_app

pytestmark = pytest.mark.unit

LAT, LON = "48.8577", "2.3511"
URL = "postgresql+asyncpg://user:password@localhost:5432/registry"


class Locator:
    def __init__(self, error: Exception | None) -> None:
        self.error = error

    async def fetch_located_catalogs(self, **_: Any) -> Sequence[Any]:
        if self.error:
            raise self.error
        return []


@pytest.fixture
def logged() -> Iterator[list[str]]:
    """Every line from any logger, the app's own two included: they do not propagate."""
    lines: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(self.format(record))

    # First, as the app sets its loggers up only while they have no handler.
    configure_client_log()
    configure_admin_log()
    handler = Collect()
    loggers = [logging.getLogger(name) for name in (None, "registry.clients", "registry.admin")]
    for logger in loggers:
        logger.addHandler(handler)
    yield lines
    for logger in loggers:
        logger.removeHandler(handler)


@pytest.mark.parametrize(
    ("path", "error", "status"),
    [
        (f"/locate?lat={LAT}&lon={LON}", None, 200),
        (f"/locate?lat={LAT}", None, 422),
        (f"/locate?lat={LAT}&lon=x{LON}", None, 422),
        (f"/locate/?lat={LAT}&lon={LON}", None, 404),
        (f"/locate?lat={LAT}&lon={LON}", RuntimeError("boom"), 500),
    ],
)
async def test_no_log_line_holds_the_position(
    logged: list[str], path: str, error: Exception | None, status: int
) -> None:
    settings = Settings(database_url=URL, environment="test", base_url="http://testserver")
    app = create_app(settings)
    app.state.settings = settings

    @asynccontextmanager
    async def open_catalog_reader() -> AsyncIterator[Locator]:
        yield Locator(error)

    app.state.open_catalog_reader = open_catalog_reader
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(path)

    assert response.status_code == status
    assert response.headers["referrer-policy"] == "no-referrer"
    ours = [line for line in logged if "HTTP Request:" not in line]  # httpx, the test's own client
    assert any('"/locate' in line for line in ours)
    assert not [line for line in ours if LAT in line or LON in line]


def test_the_image_serves_without_an_access_log() -> None:
    """uvicorn's access log prints the query string."""
    dockerfile = Path(__file__).parents[2] / "Dockerfile"
    commands = [line for line in dockerfile.read_text().splitlines() if line.startswith("CMD")]

    assert commands
    assert all("--no-access-log" in command for command in commands)
