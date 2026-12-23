# Locate

`GET /locate` answers with the catalogs for a reader's place. A reading app sends the reader's
position and gets back a list of catalogs, in the same shape as the top-level feed: the ones the
reader can use near them first, then their region's and the regions nearby, their country's and
the countries nearby, and the world's.

## Try it

Each link is a reader somewhere; the answer is what that reader's app would show. The console
([/dev](https://registry.thoriumreader.com/dev)) can locate your own position or any coordinates you
enter, and shows the answer as each reader app would receive it.

| Reader | Link |
|---|---|
| Paris | [/locate?lat=48.8534&lon=2.3488](https://registry.thoriumreader.com/locate?lat=48.8534&lon=2.3488) |
| Montreuil, next to Paris | [/locate?lat=48.8617&lon=2.4413](https://registry.thoriumreader.com/locate?lat=48.8617&lon=2.4413) |
| Brussels | [/locate?lat=50.8503&lon=4.3517](https://registry.thoriumreader.com/locate?lat=50.8503&lon=4.3517) |
| Ghent, Flanders | [/locate?lat=51.0543&lon=3.7174](https://registry.thoriumreader.com/locate?lat=51.0543&lon=3.7174) |
| Dunkerque, 10 km from Flanders | [/locate?lat=51.0343&lon=2.3768](https://registry.thoriumreader.com/locate?lat=51.0343&lon=2.3768) |
| Liège, Wallonia | [/locate?lat=50.6326&lon=5.5797](https://registry.thoriumreader.com/locate?lat=50.6326&lon=5.5797) |
| Sion, Valais | [/locate?lat=46.2331&lon=7.3606](https://registry.thoriumreader.com/locate?lat=46.2331&lon=7.3606) |
| Geneva | [/locate?lat=46.2044&lon=6.1432](https://registry.thoriumreader.com/locate?lat=46.2044&lon=6.1432) |
| Monaco | [/locate?lat=43.7384&lon=7.4246](https://registry.thoriumreader.com/locate?lat=43.7384&lon=7.4246) |
| Nice, 15 km from Monaco | [/locate?lat=43.7102&lon=7.262](https://registry.thoriumreader.com/locate?lat=43.7102&lon=7.262) |
| The middle of the Atlantic | [/locate?lat=30&lon=-40](https://registry.thoriumreader.com/locate?lat=30&lon=-40) |
| No position | [/locate](https://registry.thoriumreader.com/locate) |

Locally, replace the host with `http://localhost:8000`. The answers depend on the catalogs'
coverage and points, which editors set in the back office.

## Request

```
GET /locate
GET /locate?lat=48.85&lon=2.35
GET /locate?restrict=opds&lat=48.85&lon=2.35
```

| Param | |
|---|---|
| `lat` | Latitude, WGS84 decimal degrees, from -90 to 90. A `.` for decimals, any precision |
| `lon` | Longitude, WGS84 decimal degrees, from -180 to 180 |
| `restrict` | As on the feed and search, see [Restricting](../README.md#restricting-the-feed-and-search) |

Send both coordinates or neither. A client without a position (the reader refused, or the device
has none) sends plain `/locate` and gets global catalogs only.

Each of these is the public API's usual 422, with FastAPI's `detail` list naming the field:

- one coordinate alone (`/locate?lat=48.85`)
- an empty value (`/locate?lat=&lon=`)
- a value out of range (`lat=90.01`, `lon=-180.01`)
- `NaN`, `inf`, or anything that is not a number

Two decimals (about 1.1 km) are plenty, and a client should round before sending.

**A reader's position is never stored**, rounded or not: it answers the request and is dropped. The
app writes no access log, never logs a URL, and sends `Referrer-Policy: no-referrer` so a browser
does not repeat the position in its next request. The platform in front of the app has to be set up
the same way, because by default it keeps full URLs. On Google Cloud:

- **Request log**: exclude these requests on the `_Default` log sink, with the filter
  `resource.type="cloud_run_revision" AND httpRequest.requestUrl=~"/(locate|dev/simulate)"`
  (the console sends its position through `/dev/simulate`).
- **Cloud Trace**: Cloud Run samples requests into it with their URL, and a log exclusion does not
  apply there. Disable the Cloud Trace API.

Language plays no part: `Accept-Language` does not filter or reorder `/locate`, unlike the feed.

## How catalogs are ranked

The reader's point is placed in a country and its subdivisions, and near every other country and
subdivision within the nearby distance (50 km) (below). Then, in one statement:

1. **Near**: every catalog with a point within the max distance (100 km), nearest first, whatever
   its coverage: a city library, but also a region's or a small country's that was given a point.
2. **Region**: `subdivisions` catalogs covering a subdivision the reader is in, the most specific
   first: a department's catalog before its region's.
3. **Nearby region**: `subdivisions` catalogs covering a subdivision the reader is near, nearest
   first.
4. **Country**: `country` catalogs for the reader's country.
5. **Nearby country**: `country` catalogs for a country the reader is near, nearest first.
6. **World**: `global` catalogs.

A reader in Dunkerque gets Nord's catalogs, then Flanders' (10 km away), then France's, then
Belgium's. A region across a border or a department line ranks above the reader's own country,
never above the reader's own region.

A catalog appears once, in its best tier; ties break on title. At most 100. Catalogs that declared
no coverage never appear; published catalogs that are not recommended do. Drafts never do.

A point given to a national or regional catalog makes it rank first for every reader within the
max distance, even across a border: that is how a Monaco catalog reaches readers in Nice. Give such
a catalog a point only when that is wanted.

The max distance is the setting `REGISTRY_LOCATE_MAX_DISTANCE_KM` (default 100). The nearby
distance is `REGISTRY_LOCATE_NEARBY_DISTANCE_KM` (default 50; 0 turns the nearby tiers off).

## Placing a reader

Boundary shapes live in the `boundaries` table, loaded per dataset:

```
make boundaries SOURCE=natural-earth-admin0   # countries
make boundaries SOURCE=natural-earth-admin1   # regions, departments, states
make locate-check                             # real places against the loaded shapes
```

Both datasets are [Natural Earth](https://www.naturalearthdata.com/) 10m (public domain), pinned
to a release and checked by SHA-256. A load replaces that dataset's rows in one transaction and
prints the shapes it could not match to our ISO tables. Another dataset is one more entry in
`SOURCES` in `registry/cli/boundaries.py`. Load each environment once, and again when the dataset or
our ISO tables change, about once a year. A database with no boundaries places nobody: every
reader gets global catalogs only, which `make live-check` reports.

- A point is in every shape that contains it, and in every ancestor of those subdivisions
  (`subdivisions.parent_code`): a reader in Bobigny is in `FR-93` and `FR-IDF`.
- A point in no shape (a coast drawn coarsely, a small island) takes the nearest shape within
  20 km; beyond that it is in nothing.
- A point is near every shape within the nearby distance that it is not in, and near the
  ancestors of those subdivisions unless it is in them: a reader in Dunkerque is near `BE-VWV`
  and `BE-VLG`, but not near `FR-HDF`, which it is in. A point at sea farther than the nearby
  distance from every shape gets no region or country catalogs: only those with a point within the
  max distance, and global ones.
- Countries come from the country shapes, so Monaco, Andorra, Liechtenstein and San Marino, which
  have no region shapes, still resolve.

Known gaps of this dataset:

- **Small departments are drawn coarsely.** Paris has 16 points and covers Montreuil, so a
  Montreuil reader is placed in Paris (`FR-75C`) rather than Seine-Saint-Denis (`FR-93`). The
  region (`FR-IDF`) is right. A finer dataset for a country can be loaded as another source.
- **Regions whose borders changed** (Latvia, North Macedonia, Norway, Estonia, three regions of
  Kazakhstan) place readers in the country only. Renamed regions with unchanged borders (French
  overseas departments, Poland, Czechia, Guatemala) are mapped to their current codes.
- **Kosovo** is not in our ISO country table, so it is skipped.
- **The 20 km fallback and the nearby distance do not cross ±180° longitude**, so a point just off
  the coast of Fiji or Chukotka on the far side of that line is at sea.

## The `locate` link

The top-level feed advertises the endpoint as an RFC 6570 template:

```json
{
  "href": "https://registry.thoriumreader.com/locate{?lat,lon}",
  "type": "application/opds-registry+json",
  "rel": "locate",
  "templated": true
}
```

A client expands it before sending: `{?lat,lon}` becomes `?lat=48.85&lon=2.35`, or nothing when
the position is unknown. A restricted feed links to `/locate?restrict=…{&lat,lon}`, so the client
stays inside its restricted view. Opening the template as a plain URL (a browser's JSON viewer
does this) asks for `/locate{` and gets a 404, as the `search` template does. The console's
explorer asks for each value instead.

## Response

`200`, an OPDS 2.0 feed that validates against `schema/feed.schema.json`, with:

- `metadata`: `title` and `numberOfItems`. No paging, like the top-level feed, so no `itemsPerPage`.
- `links`: `self` (the request, with its coordinates and restriction) and the `locate` template.
- `catalogs`: each rendered exactly as in the feed and search. A catalog's point is never in it.

Without a position, or for a position the registry cannot place, the answer is still `200`.

## Media types

| Document | Media type |
|---|---|
| A list of catalogs: the top-level feed, `/search`, `/locate`, and the links to them | `application/opds-registry+json` |
| A single catalog: `/catalogs/{id}` and each catalog's `self` link | `application/opds-catalog+json` |
| A library's own OPDS 2.0 feed (its `catalog` link) | `application/opds+json` |

One media type per document shape, so a client can tell a list from a single catalog before it
reads the body.

## Code and tests

| | |
|---|---|
| `api/routes/locate.py` | The route and the both-or-neither check |
| `services/locate_service.py` | No position: global only; otherwise the ranked query |
| `repositories/place_repository.py` | Placing a point (`READER_PLACE`) and the ranking (`LOCATED_CATALOGS`) |
| `cli/boundaries.py` | `make boundaries`: the datasets and the loader |
| `tests/integration/test_locate_ranking.py` | Every ranking rule, on invented shapes |
| `tests/integration/test_boundaries.py` | Loading, placing, the 20 km coast rule, nearby places |
| `tests/unit/test_locate_privacy.py` | No log line holds the position |
| `scripts/locate_check.py` | `make locate-check`: real places against a loaded database |
| `make live-check` | The feed's media type and `locate` link; `/locate` places a reader in Paris |
