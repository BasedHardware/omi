# apps-catalog: oracle

Integration base: `ca5edc7eeac4d2d2ad29eff23ad0cc6d903e95be`. The named parity factory
mounts the fifteen routes through the real HTTP shell and appsstore adapter. The captain
owns the registry entry in `cmd/parityd/main.go`; see
[parityd registration](requests/parityd-registration.md).

The full corpus is blocked on fixture support. Both runners seed Redis strings with
`SET`; populated sets and a request-wide Redis outage need shared harness support.
The corpus retains those scenarios. The full replay cannot supply a valid baseline
until the fixtures are supported and recorded. See
[parity harness inputs](requests/parity-harness-inputs.md).

## Live verification at the integration pin

| Layer | Result |
| --- | --- |
| Build, vet, architecture and lint with temporary registry entry | Pass, lint reported 0 issues |
| Race tests with local Postgres, Firestore and Redis wrappers | 84 top-level tests passed in appscatalog, appscatalog/rules and appsstore, zero skipped |
| Full Python recorder on the original Redis seed shape | 6 recorded, 73 rejected |
| String-compatible diagnostic subset with corrected synthetic authorization | 40 recorded and replayed; 19 passed |
| Comparator self-test on the 40 recorded cases | 157 of 157 differences detected, including the harness controls |
| Live mutation | Pending a 1.00 baseline |

```text
PARITY unit=apps-catalog score=0.47 passed=19 total=40 failed=21 errors=0 unexplained=27 cost_over=0 rules_uncovered=0 stale=0 executed=40 comparisons=2449 python=a0bbc3ab6bdb harness=199c96a6807e
SELFTEST unit=apps-catalog mutations=8 cases=42 applied=157 detected=157 missed=0
```

The subset omitted Redis sets belonging to other synthetic viewers and excluded 39
cases that need a seeded set for the request viewer or a Redis outage. The corpus
contains the 40 recorder outcomes and all 39 pending cases. The validation cases
use the harness's `validation-message` rule. No expected Go outcome was set.

Every failing subset case had the A4 catalog-age header departure. Three also
differed on A3 capability ordering (six positions). No cost overruns were measured
in this subset. The pending cases and the shared treatment of A3 and A4 still gate
the whole-unit score. Python's capability set order can vary between recordings.

## Original draft verification

| Layer | What | Result |
| --- | --- | --- |
| Compiled | `go build ./...`, `go vet` on the three packages and `cmd/apid` | clean |
| Lint | `make lint` (whole module) | 0 findings in `internal/api/appscatalog`, `internal/adapters/appsstore` and `cmd/apid/mount_appscatalog.go`; see the final report for findings in other owners' files |
| Structure | `make arch` | 0 problems |
| Unit | `internal/api/appscatalog/rules` and `internal/api/appscatalog` on scripted ports, routes driven through `Route.Handle` | pass, `-race` |
| Emulator | `internal/adapters/appsstore` on the Firestore emulator and a private Redis, including the routes over the real adapter and counted Firestore reads | pass, `-race`, no skip |
| Binary | `apid -print-routes` and `-print-env` with `units_gen.go` regenerated locally (not committed) | 15 routes, 6 keys |
| Oracle | none | not run: no harness |

Command: `bin/omi-heavy run -- ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 -v ./internal/api/appscatalog/... ./internal/adapters/appsstore/...`
with a JDK on `PATH`.

## Corpus

The original corpus has 79 `parity-case/v1` files in `parity/corpus/apps-catalog/`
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
| `GET /v1/apps/{app_id}` | 15 |
| `GET /v1/apps/{app_id}/reviews` | 3 |
| `GET /v1/apps/tester/check` | 2 |
| the five static lists | 5 |

By viewer: anonymous 33, another user 29, the owner 9, a tester 5, a new user 3.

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
| `signals.usage`, `model.build`, `creators.deleting` | 1, 1, 1 | detail with no cached usage (departure A7), a document the model refuses, a deleting creator on detail |
| `viewer.enabled`, `viewer.tester`, `static` | 2, 2, 5 | enabled ids, tester check, the fixed lists |
| `decode` | 6 | FastAPI's 422 for an out-of-range, non-numeric and non-boolean parameter, and for two at once |
| `cache.shared` | 1 | the shared Redis list present and no `plugins_data` document: the catalog is served from the cache alone |
| `shell.gate`, `shell.auth` | 1, 1 | a deleting viewer on a user route; a user route with no credentials |
| `A1` | 2 | `apps-catalog-a1-redis-down-v2`, `apps-catalog-a1-redis-down-approved` |
| `A3`, `A4` | 1, 1 | `apps-catalog-v2-groups-basic` |

Departures A5, A6 and A7 name the cases `apps-catalog-approved-apps-basic`,
`apps-catalog-user-list-owner-sees-own-private-and-pending` and
`apps-catalog-detail-usage-not-cached`. A2 is held by a Go test
(`TestDecidePopularNeverListsAPrivateApp`), not a case.

Original draft assumptions and departures:

- `capabilities` and notification `scopes` are Python sets with a per-process order; the
  corpus needs a shared comparison rule for those set-backed arrays.
- `score` on the v1 lists depends on earlier requests in Python (departure A5).
- `X-Omi-Catalog-Age` is a header only Go sends.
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

Designed costs for every route are in `DESIGN.md` "Cost per unit". Known to exceed Python
today: `GET /v1/apps` reads the viewer's tester document and own apps on every request
(2 + max(1, U) reads) where Python remembers them for 30 s per process (departure A6), so
`cost_over` will be non-zero for a second `GET /v1/apps` by the same viewer within 30 s.

## Mutation run (by hand, 2026-12-10)

Each mutation was applied to `internal/api/appscatalog/rules/visibility.go` by a script,
`go test -count=1 ./internal/api/appscatalog/...` was run, and the file was restored. The
unmutated run passes.

| Mutation | Failing tests |
| --- | --- |
| The user list shows any app that is not public and not the viewer's (`userListed` default branch returns true) | `TestDecideListsByTheSurfaceRule` (5 subtests), `TestDecideNeverShowsAPrivateAppToAStranger`, `TestMineNeverShowsAnotherUsersPrivateApp` |
| Detail treats every app as available | `TestDecideDetailAnswersNotFoundForbiddenOrListed/an_approved_private_app_does_not_exist_for_a_guesser` |
| The public catalog ignores `approved` and `private` | `TestCatalogDecidesAgainOnEveryCachedRecord`, `TestDecideListsByTheSurfaceRule` (2 subtests), `TestDecideNeverShowsAPrivateAppToAStranger` |
| A deleting creator's apps stay visible | `TestCatalogDecidesAgainOnEveryCachedRecord`, `TestDecideDetailAnswersNotFoundForbiddenOrListed` (1 subtest), `TestDecideListsByTheSurfaceRule` (1 subtest), `TestDetailRefusals` |
| The popular list ignores `private` | `TestDecideNeverShowsAPrivateAppToAStranger`, `TestDecidePopularNeverListsAPrivateApp`, `TestPopularListsApprovedPopularAppsMostInstalledFirst` |
| Installed search ignores the MCP rule | `TestDecideListsByTheSurfaceRule` (1 subtest), `TestSearchInstalledLooksUpEnabledAppsById` |

Six of six detected. The second mutation is caught by one subtest only: detail's "available"
step and its "approved" step overlap for every app but an approved private one, so that one
table row is what holds the rule.

The mutation results above predate the live parity harness.
