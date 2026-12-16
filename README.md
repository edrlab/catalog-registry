# Catalog Registry

[![tests](https://github.com/edrlab/catalog-registry/actions/workflows/ci-test.yaml/badge.svg)](https://github.com/edrlab/catalog-registry/actions/workflows/ci-test.yaml) [![lint](https://github.com/edrlab/catalog-registry/actions/workflows/ci-lint.yaml/badge.svg)](https://github.com/edrlab/catalog-registry/actions/workflows/ci-lint.yaml) [![schemas](https://github.com/edrlab/catalog-registry/actions/workflows/ci-schema.yaml/badge.svg)](https://github.com/edrlab/catalog-registry/actions/workflows/ci-schema.yaml) [![audit](https://github.com/edrlab/catalog-registry/actions/workflows/ci-audit.yaml/badge.svg)](https://github.com/edrlab/catalog-registry/actions/workflows/ci-audit.yaml) [![docker build](https://github.com/edrlab/catalog-registry/actions/workflows/ci-docker-build.yaml/badge.svg)](https://github.com/edrlab/catalog-registry/actions/workflows/ci-docker-build.yaml)
[![python](https://img.shields.io/badge/python-3.13-blue.svg)](https://www.python.org/downloads/) [![ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff) [![live](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fregistry.thoriumreader.com%2Fhealth%2Flive&query=%24.status&label=registry.thoriumreader.com&color=brightgreen)](https://registry.thoriumreader.com) [![cloud run revision](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fregistry.thoriumreader.com%2Fhealth%2Flive&query=%24.revision&label=Cloud%20Run%20revision&logo=googlecloud&logoColor=white&color=4285F4)](https://registry.thoriumreader.com/health/live)

This project is part of EDRLab's OPDS Interoperability Task Force.

## What it is

A registry of OPDS catalogs: public, academic, school and specialized libraries, plus public domain
and open access publications. It is pre-loaded in Thorium Reader (all platforms) and dedicated
reading devices, so readers can discover libraries on a wide variety of platforms.

Live: [registry.thoriumreader.com](https://registry.thoriumreader.com)

- Recommended catalogs, ranked by the reader's language
- Full-text search: title, place name or city ([`docs/search.md`](docs/search.md))
- Responses compressed to what each reader can decode: zstd, brotli, gzip or plain ([`docs/performance.md`](docs/performance.md))
- A dev console at `/dev` to see the feed and search as different reader apps would

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and Docker. Python 3.13 is fetched automatically.

```
make setup      # uv sync, then .env from .env.example
make up         # database, migrations, API on http://localhost:8000
make seed       # the recommended catalogs
make down       # stop, keep the data
make clean      # stop, drop the volume
```

If port 5432 is taken, run `make up DB_PORT=55432` and
match it in `.env`.

`make up` migrates but does not seed, so a fresh registry is empty until `make seed`.

## Make targets

`make` on its own lists them with descriptions.

| | Targets |
|---|---|
| Run | `setup`, `up`, `down`, `clean`, `run` (API on the host, needs `up`), `logs`, `psql` |
| Data | `seed`, `seed-libraries` (needs `data/libraries.json`), `seed-sample`, `add ARGS="<url> --kind public"` |
| Database | `migrate`, `revision m="add x"`, `check-db` |
| Quality | `test`, `lint`, `fmt`, `schema-check` |
| Search | `search-score`, `search-cases`, `reference-data`, `bench N="10 1000"` |
| Check | `live-check URL=...` |
| Generate | `env`, `enums`, `seed-schema` |
| Docker | `docker-build`, `docker-run`, `stop` |

## Endpoints

Local: `http://localhost:8000`. Production: `https://registry.thoriumreader.com`. Use that name,
not the `*.run.app` address, for anything a reader device uses.

| Endpoint | |
|---|---|
| `GET /?restrict=` | The top-level feed, `application/opds-registry+json`, ranked by `Accept-Language`. See [Restricting](#restricting-the-feed-and-search) |
| `GET /search?query=&page=&restrict=` | Search, 50 per page and at most 100 results (`page` is 1 or 2), same media type. An empty query returns an empty feed |
| `GET /locate?lat=&lon=&restrict=` | Catalogs for a place, same media type. WGS84 decimal degrees, both or neither; anything else is 422. Catalogs near the reader first, then their region's, country's and the world's. See [`docs/locate.md`](docs/locate.md) |
| `GET /catalogs/{id}` | One catalog, `application/opds-catalog+json`. 404 problem+json if unknown, 422 if the uuid is malformed |
| `GET /dev` | The console. Reading a library's own feed from it works only on a local run |
| `GET /health/live` | Liveness. Does not touch the database |
| `GET /health/ready` | Readiness. 503 when the database is unreachable |

```
curl -s 'http://localhost:8000/search?query=wallis'
```

Check a running or deployed registry end to end (health, feed, compression, every documented search):

```
make live-check
make live-check URL=https://registry.thoriumreader.com ARGS="--deployed"
```

## Documentation

| | |
|---|---|
| [`docs/development.md`](docs/development.md) | Setup, the daily loop, configuration, migrations, the seed, testing, benchmarks, troubleshooting |
| [`docs/search.md`](docs/search.md) | The query syntax, ordering, paging, reference data and operating notes |
| [`docs/locate.md`](docs/locate.md) | `/locate`: catalogs for a reader's place, its parameters, link and media types |
| [`docs/performance.md`](docs/performance.md) | Why a search is one database round trip, how to measure it, what compression each client gets |
| [`docs/search-test-cases.md`](docs/search-test-cases.md) | The searches used to check search and how to run them (`make search-score`) |
| [`docs/importing.md`](docs/importing.md) | `make add`: import a catalog from its live OPDS feed |
| [`docs/icons.md`](docs/icons.md) | Catalog icons: upload, conversion to a 512 px PNG by a Cloudflare Worker, storage in R2, errors and settings |
| [`docs/schemas.md`](docs/schemas.md) | The `schema/` directory: contract, vendored and generated files |

## Data

| | |
|---|---|
| `data/recommended.json` | Seed source for `make seed`, idempotent. Removing an entry does not unrecommend its row (see `docs/development.md`) |
| `data/libraries.json` | `make seed-libraries`: active and readable at `/catalogs/{id}`, **not recommended**, so absent from the top-level feed |
| `data/dev-sample.json` | Invented data for trying ranking by hand (`make seed-sample`) |
| `demo/` | Example output and the contract-test corpus |

## Restricting the feed and search

Some apps and devices cannot use every catalog (no browser, or libraries only). They add one query
param to `/`, `/search` and `/locate`, a comma-separated list:

| `restrict=` | Keeps |
|---|---|
| `opds` | Catalogs with a `catalog` link of type `application/opds+json` (OPDS 2.0 only). HTML-only catalogs are dropped |
| `no-open` | Drops every catalog that has `open` among its kinds |
| `no-audiobook` | Drops a catalog whose publication types are audiobook and nothing else (today, Librivox). A catalog that also has ebooks or comics stays, and so does one that lists no types |
| `opds,no-open,no-audiobook` | All three. Any combination works |

```
curl -s 'http://localhost:8000/?restrict=opds,no-open'
curl -s 'http://localhost:8000/search?query=paris&restrict=opds'
curl -s 'http://localhost:8000/?restrict=no-audiobook'
```

A restriction only removes catalogs, never reorders them. The registry's own links keep it (the
feed's `self`, `search` and `locate` links, and every page link of a search), so a client stays inside its
restricted view. An unknown value is a 422. The console has a box for each.

## Language ranking

A catalog that declares `supportedLanguages` is returned only when the request's
`Accept-Language` matches one of them. The matches come first, in the client's own order of
preference and then by how specifically the tags agree. Catalogs scoped to no language serve every
reader and follow them.

With no `Accept-Language` (or one that cannot be read) only the catalogs scoped to no language are
returned. `Accept-Language: *` says any language will do and returns everything.

What `GET /` returns for the seed catalogs (Project Gutenberg and Librivox declare no language):

| `Accept-Language` | Feed |
|---|---|
| (none) | Project Gutenberg, Librivox |
| `ja` (no catalog in it) | Project Gutenberg, Librivox |
| `fr;q=0` (French refused), `;;;` (unreadable) | Project Gutenberg, Librivox |
| `it` | Liber Liber, then Project Gutenberg, Librivox |
| `en` | Standard Ebooks, then Project Gutenberg, Librivox |
| `fr` | the four French catalogs, then Project Gutenberg, Librivox |
| `fr, en` | the French catalogs, Standard Ebooks, then Project Gutenberg, Librivox |
| `*` | every recommended catalog |

`restrict=` (above) is applied first, so with no language and `restrict=opds` the feed is Project
Gutenberg alone.

Matching is a whole-subtag prefix in either direction. `fr-FR` finds a `fr` catalog, `fr` finds
a `fr-BE` one, and `fr-BE` does not match `fr-CA`.

The module docstring of `src/registry/domain/language.py` explains why neither RFC 4647
procedure works on its own. Filtering only widens, Lookup only narrows.
