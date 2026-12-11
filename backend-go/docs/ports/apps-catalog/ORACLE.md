# Apps catalog oracle

The parity factory serves the fifteen routes through the HTTP shell and appsstore
on local Firestore and Redis. Fixtures seed enabled IDs through `given.redis_sets`
and simulate outages with `given.redis_down`.

## Round 12 verification

Integration base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`, merged into
`b55374935dca214c2512800ff6c00d74b5fa61b2`. Replay used Python recordings
`a0bbc3ab6bdb` and harness digest `58981b0b233a`.

| Check | Merged baseline | With the adapter regression test |
| --- | --- | --- |
| Python → Go replay | 80/80 (1.00) | 80/80 (1.00) |
| `make parity-selftest UNIT=apps-catalog` | 345/345 (100%) | 345/345 (100%) |
| `make parity-mutate UNIT=apps-catalog`, seed 1 | 13/20 (65%) | 16/20 (80%), gate passed |

Both runs had zero replay errors, unexplained differences, cost overruns, and
must-kill survivors. The passing mutation run had 12 kills from replay and
four from adapter package tests.

The earlier replay-only gate killed 12/20. Round 12 counts an existing adapter
test that checks the shared Redis timestamp text. The new
`TestPublicServesFirestoreAfterOneRejectedCacheWrite` exercises a cold catalog
with a Redis identity that can read but cannot write. It checks that Firestore
still supplies the app and the adapter counts one failed publication. Mutants
05, 15, and 19 repeat that attempt at different points in the cache write path.

The remaining survivors were 01 (repeated detail access, with the creator
lookup cached and no tester read on the successful path), 03 (alternate exponent
spelling for the same JSON number), 04 (empty capability guard outside the
reachable capability filter), and 08 (missing coverage of a chat tool with an
omitted HTTP method).

`go build ./...`, `go vet ./...`, `make arch`, and `make lint` passed, with
zero lint issues. The Firestore and Redis race run passed for appsstore,
appscatalog, and the production and parity mount packages.

The usage refill fixture covers the money-cache write and fractional price
encoding. Earlier results are in the
[mutation observability request](requests/parity-mutation-observability.md).

## Corpus

The corpus has 80 `parity-case/v1` files in `parity/corpus/apps-catalog/`
(floor: 40). All IDs are synthetic. The cases were generated from a shared fixture.

The fixture is sixteen `plugins_data` documents, one of each visibility class: four approved
public apps in different sections, a popular one, a persona, a disabled one, a paid one, the
owner's private app, the owner's unapproved public app, an approved private app, another
user's private app, an unapproved app granted to a tester, a private MCP connection, an app
whose creator has a deletion marker, and a document the wire model refuses. Around them: a
tester document, install counters (one negative), reviews (one without text, one with a
fractional score), enabled sets for two viewers, usage counters for two apps and one paid
marker.

By route:

| Route | Cases |
| --- | --- |
| `GET /v2/apps` | 18 |
| `GET /v2/apps/capability/{capability_id}/grouped` | 3 |
| `GET /v1/approved-apps` | 4 |
| `GET /v1/apps/popular` | 1 |
| `GET /v1/apps` | 7 |
| `GET /v1/apps/enabled` | 2 |
| `GET /v2/apps/search` | 19 |
| `GET /v1/apps/{app_id}` | 16 |
| `GET /v1/apps/{app_id}/reviews` | 3 |
| `GET /v1/apps/tester/check` | 2 |
| the five static lists | 5 |

The original 79 cases cover 33 anonymous requests, 29 from another user, nine
from the owner, five from a tester and three from a new user. The added detail
case observes both Redis writes after counting four usage events.

By rule id (a case can carry several):

| Rule id | Cases | What it covers |
| --- | --- | --- |
| `visibility.public` | 11 | approved public apps only; persona, disabled, private, unapproved and a deleting creator's app left out |
| `visibility.popular` | 1 | the popular list |
| `visibility.user` | 5 | owner sees own private and unapproved; another user sees neither; a tester sees a granted unapproved app; a new user; without reviews |
| `visibility.search-public`, `-mine`, `-installed` | 1, 2, 3 | the three candidate sets, for the owner, another user and a user with nothing enabled |
| `visibility.detail` | 12 | public, owner of private and of unapproved, another user (404), tester on an approved private app (403), tester on a granted unapproved app (404), private MCP connection (404), unknown id, deleting creator |
| `sections`, `sections.master-category` | 11, 2 | grouped view, each capability page, capability over category, an unknown capability, both grouped-by-category shapes |
| `rank`, `page`, `pytext.title` | 6, 7, 2 | score and install order, offset and limit, past the end, category links, titles of unknown ids |
| `search.match`, `search.filter`, `search.sort` | 4, 2, 6 | trimmed and case-folded query, name before description, blank and unmatched queries; category, capability and rating filters; the named sorts and an unknown sort |
| `reviews.rating`, `reviews.listed` | 4, 4 | averages with a fractional and a missing-text review; the reviews route for an app with reviews, without, and unknown |
| `billing` | 2 | payment link with the viewer as client reference; headers of a Play build with Play billing off |
| `signals.usage`, `model.build`, `creators.deleting` | 2, 1, 1 | detail with no cached usage, a document the model refuses, a deleting creator on detail |
| `viewer.enabled`, `viewer.tester`, `static` | 2, 2, 5 | enabled ids, tester check, the fixed lists |
| `decode` | 6 | FastAPI's 422 for an out-of-range, non-numeric and non-boolean parameter, and for two at once |
| `cache.shared` | 1 | the shared Redis list present and no `plugins_data` document: the catalog is served from the cache alone |
| `shell.gate`, `shell.auth` | 1, 1 | a deleting viewer on a user route; a user route with no credentials |
| `A1` | 2 | `apps-catalog-a1-redis-down-v2`, `apps-catalog-a1-redis-down-approved` |
| `A3`, `A4` | 1, 1 | `apps-catalog-v2-groups-basic` |

A5 needs two requests against the same Python process: build a ranked v2 list, then
read the v1 list. The current harness resets process state between cases.
A6's warm-process read costs also require repeated requests.

Scoped `set-order` compares Redis enabled IDs and the case's set-backed capability
and notification fields. `go_only_headers` checks the exact age header on
snapshot-backed responses.

## Fixture limits

- Pydantic's lax mode accepts stored values Go refuses (a number as a string, `1` for a
  flag). `BuildApp` accepts the forms `models/app.py` documents; the fixture has one refused
  document (no `name`) and no lax-typed one. Real documents may show more.
- A stored document without `private` or `approved`: Python's queries skip it and its detail
  rule reads `app['private']` directly. Go treats a missing flag as false. No case seeds one.
- A stored review with text that the wire model refuses (no `uid`, no parsable `rated_at`,
  no numeric `score`): Go answers `500` with reason `review_malformed` on the reviews route,
  where Python's response validation also fails the request. In a rating average, a score
  that is not a number counts as 0 in Go; what Python does with one is unrecorded. No case
  seeds either.
- The shared cache value written by an older Python as a Python literal rather than JSON is a
  miss in Go.
- Float forms: Go writes Python's `repr` for `rating_avg`, `price`, `money_made` and review
  scores (`rules.FloatJSON`, table-tested against values computed in Python); the last digit
  of a `score` computed with `math.Log` could differ by one unit and is rounded to four
  places on both sides.

## Cost table

Original Go measurements on the emulator
(`internal/adapters/appsstore`, a counter on every Firestore read):

| Path | Firestore document reads |
| --- | --- |
| Public catalog, cold (two matching documents) | 2 |
| Public catalog, snapshot fresh | 0 |
| Public catalog, shared Redis list present | 0 |
| Public catalog, Redis unreachable | 0 (refused first; departure A1) |
| Three creators' deletion markers, cold / within 30 s | 3 / 0 |

Designed costs for every route are in `DESIGN.md` "Cost per unit". `GET /v1/apps` reads the tester grant and
queries private and unapproved public apps on each request. Python caches that
slice for 30 s per process (A6).
