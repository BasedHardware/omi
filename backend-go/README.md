# backend-go

Omi's Go backend includes the HTTP API, streaming services and a durable job queue
on Postgres. See [cmd/apid](cmd/apid/README.md) for the API units and
[Python values in Go adapters](internal/platform/pyvalue/README.md) for conversion rules.

Agents and people start with [AGENTS.md](AGENTS.md). The reasons behind the rules are in
[docs/patterns.md](docs/patterns.md).

## Status

- `internal/queue` and `internal/platform` are the foundation: reviewed shape, enforced rules.
- `internal/batchunit` with `internal/adapters/batchdocs` is the reference kind and the reference
  adapter. Together they show a paid call that is charged once and recovered after a crash, and a
  Firestore write that an account deletion can always stop.
- `internal/conformance` and `cmd/jobd` hold the flow, stub adapter and binary ported from the
  language bake-off. They exist so the conformance kit (a black-box suite of 261 cases, a
  kill-and-restart run and a load run) can drive the queue end to end. `cmd/jobd` is a kit binary:
  it binds to every interface and exposes unscoped read, redrive and erase routes, so it must
  never become a production server by small additions. Production gets its own `cmd/<binary>`.
  This code is held to the correctness rules but not the style rules, and is replaced by the real
  conversation finalization family.

## Dependencies

| Module | Why |
| --- | --- |
| `github.com/jackc/pgx/v5` | Postgres driver: plain SQL, typed scans, connection pools. |
| `cloud.google.com/go/firestore` | Firestore client behind `internal/platform/docstore`. Its test helpers live in `internal/platform/docstore/docstoretest`. |
| `github.com/prometheus/client_golang` | Prometheus metrics for the queue worker binary. |

Tooling is pinned in the Makefile and run through the module cache: `golangci-lint`. `go.mod`
names the minimum Go version; CI builds with exactly that version.

The linter is not a dependency of this module, so its own module graph is fetched on a machine
that has never linted. `make deps` fetches this module's graph and `make linter` builds the pinned
linter, both through `scripts/retry-download.sh`, which retries a download that dies in transit
instead of failing the check. Every check declares the edge to what it builds from, so the fetch
comes first under `make -j` and when a check runs alone; the checks themselves are never retried.

## What `make check` needs

- **Postgres 16.** Found on `PATH` or in the usual Homebrew and Debian locations, and started
  privately for the run; or set `TEST_DATABASE_URL`. Without it the check fails.
- **The Firestore emulator** (firebase-tools and a JDK). Started privately for the run; or set
  `FIRESTORE_EMULATOR_HOST`. Set `TEST_FIRESTORE_REQUIRED=1` to fail if unavailable.
- **Redis** (redis-server and redis-cli). Started privately for the run or supplied via
  `REDIS_TEST_ADDR`. Set `TEST_REDIS_REQUIRED=1` to fail if unavailable.

Without the corresponding requirement, tests for an unavailable Firestore emulator
or Redis server can skip locally.

Each test creates its own database and its own Firestore project, so two checkouts on one machine
do not disturb each other.

An integrator checking a merged batch before promoting it runs `scripts/verify-pr-ready.sh [BASE]`:
the same two steps as CI's `Backend Go gate`, migrations frozen since BASE and then `make check`.

## Local race test profile

These are the 20 slowest top-level tests in each of two uncached runs of the
race suites in `make check`. The first column refers to `85fb4ee6f` and
the second to `c0d3722a6`. Times are seconds from Go's JSON pass events.
An empty rank means outside that run's top 20. The separate lifecycle check
also runs a subset of the same tests without the race detector. Subtests
and those repeat runs are excluded.

The runs used Go 1.27, Postgres 16, Redis and the Firestore emulator.
For timing, use `GO_TEST_COUNT=-count=1` and add `-json` only to the two
`go test -race` commands in the test target. The lifecycle check parses
verbose text. The first run lacked the sibling directory containing
contracts/parity/day_keys.json. The affected day-key test passed after
restoring that input. The two runs had different concurrent loads and
upstream revisions, so use the timings to identify expensive tests.
A CI speedup estimate would require controlled runs.

Paths under readmodel/ start at internal/adapters/conversationviews/readmodel/.
Other adapter paths omit internal/adapters/.

| Before rank | After rank | Package | Test | Before (s) | After (s) |
| ---: | ---: | --- | --- | ---: | ---: |
| 1 | 1 | readmodel/readmodeltest | TestEveryRecordedTapDecodes | 65.78 | 104.88 |
| 2 | 2 | readmodel/pagefill | TestRecordedPythonTaps | 47.48 | 88.40 |
| 10 | 3 | readmodel/homeproject | TestRecordedTaps | 17.56 | 47.96 |
| 4 | 4 | cmd/workerd | TestF09MergedDocumentAdapterFencesNewerInputAndUpdatesHome | 30.35 | 30.46 |
| 3 | 5 | insightstore | TestCanonicalGraphReplay | 32.20 | 28.96 |
| 9 | 6 | readmodel/rowvisible | TestRecordedPythonTaps | 17.93 | 26.20 |
| 7 | 7 | cmd/workerd | TestRecoveryRespectsEveryFence | 22.68 | 24.78 |
| 6 | 8 | cmd/apid | TestCombinedHTTP | 23.19 | 22.51 |
| 12 | 9 | readmodel/convstore | TestRecordedPythonTaps | 15.94 | 21.20 |
|  | 10 | readmodel/detailread | TestRecordedTaps | 6.60 | 21.06 |
|  | 11 | cmd/apid | TestMissingRetryFences | 5.74 | 19.71 |
| 19 | 12 | cmd/workerd | TestBatchAuthorities | 10.65 | 18.72 |
|  | 13 | readmodel/convwire | TestRecordedTaps | 5.33 | 17.16 |
|  | 14 | readmodel/rowprep | TestRecordedTaps | 5.38 | 15.48 |
| 17 | 15 | readmodel/homemode | TestRecordedPythonTaps | 11.37 | 14.86 |
|  | 16 | conversationviews | TestCorpusList | 10.08 | 13.95 |
| 11 | 17 | cmd/workerd | TestLongSessionSavesInPartsAndTakesLateWords | 17.28 | 13.76 |
| 20 | 18 | readmodel/homeproject | TestRecordedListRowsAndDetailHolds | 10.30 | 13.64 |
|  | 19 | cmd/workerd | TestBatchEnrichment | 7.71 | 13.05 |
| 14 | 20 | cmd/workerd | TestVendorDeletion | 13.79 | 12.60 |
| 5 |  | folderstore | TestMoveAndFinalizationWriteNeitherLosesTheOther | 29.33 | see below |
| 8 |  | folderstore | TestDeleteAndMoveIntoTheFolderLeaveNoMemberBehind | 20.90 | see below |
| 13 |  | sessionstore | TestReleaseSetsAsideOnlyAudioAConversationHolds | 13.85 | 7.60 |
| 15 |  | conversationviews | TestCountAndNoiseAnswerAsPython | 11.77 | 11.63 |
| 16 |  | sessionstore | TestAudioStaysClosedBehindEveryFence | 11.59 | 6.35 |
| 18 |  | cmd/workerd | TestSplitNativeRecording | 10.98 | 3.84 |

Go excludes time spent in parallel children from the parent duration.
The two folder races now run four independent groups each. All 12 move
races and eight delete races still run, with prior membership seeded for
each starting count. The package duration includes all groups.

The package took 30.48 seconds before and 16.20 seconds after.

| Other checks | Before (s) | After (s) | Change |
| --- | ---: | ---: | --- |
| TestBatchMobileStorageHasIndependentBudget | 4.43 | 0.20 | Check the first upload deadline directly. |
| TestOpenWaitsShareOneSubscriptionConnection | 1.10 | 0.05 | Wait until all 300 requests arm their timers after reading Redis. |
| TestALostHubSubscriptionSendsOpenWaitsToThePoll | 0.21 | 0.01 | Cancel after the wait arms its timer. |
| TestBounds | 1.00 | 0.05 | Give only the stalled request a 50 ms timeout. |
| TestHeaderStallReturnsWithinClientTimeout | 0.30 | 0.30 | Join the loopback handler on cancellation and verify that the request arrived. |

The combined HTTP test still waits a full 20 seconds through the server.
The session poll check runs alongside it. The graph replay still seeds
every stored row but converts a repeated template only once.

A scan of normalized test bodies found the same renewal projection test
in `internal/api/entitlements/rules/plan_test.go:78` and
`internal/api/payments/rules/plan_test.go:76`. Each calls its own
implementation. Removing either would lose coverage. The two signed-zero
cases in `internal/platform/transcriptparts/fingerprint_test.go:52`
previously shared one map key. The
ordered cases now exercise both signs.

A separate run selected ten tests with `go test -race -count=1 -json`
on the same local services, first before and then after. Both runs passed.
The folderstore package with just the two races took 37.69 and 15.31 seconds.
TestCombinedHTTP took 23.89 and 20.83 seconds, TestCanonicalGraphReplay
23.43 and 19.99 seconds, and TestBatchMobileStorageHasIndependentBudget
5.69 and 0.26 seconds. A warm emulator may contribute to the difference.
