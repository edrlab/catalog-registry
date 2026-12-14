# Locate

`GET /locate` answers with the catalogs for a reader's place. A reading app sends the reader's
position and gets back a list of catalogs, in the same shape as the top-level feed.

**Today it is a placeholder.** Positions are not yet matched to catalogs, so every request gets
every recommended catalog its `restrict` allows, whatever the place, in the repository's order
(`created_at DESC, title`). The request, the link and the response shape are final, so a client can
wire the call now; only the list inside the response will change.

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
has none) sends plain `/locate`.

Each of these is the public API's usual 422, with FastAPI's `detail` list naming the field:

- one coordinate alone (`/locate?lat=48.85`)
- an empty value (`/locate?lat=&lon=`)
- a value out of range (`lat=90.01`, `lon=-180.01`)
- `NaN`, `inf`, or anything that is not a number

Two decimals (about 1.1 km) are plenty, and a client should round before sending. The app writes
no access log and never logs a URL, but the platform in front of it may: Cloud Run's request log
keeps the full URL, query string included. Rounding on the client is what keeps exact positions out
of it.

Language plays no part: `Accept-Language` does not filter or reorder `/locate`, unlike the feed.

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
- `catalogs`: each rendered exactly as in the feed and search.

Without a position, or (later) for a position the registry cannot place, the answer is still `200`.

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
| `services/locate_service.py` | Fetch, restrict, render |
| `rendering/locate_renderer.py` | The response and the `locate` template link |
| `tests/e2e/test_locate_endpoint.py` | Valid requests, every 422 case, the feed's link |
| `make live-check` | Checks the feed's media type and `locate` link, and that `/locate` answers a position and refuses one coordinate |
