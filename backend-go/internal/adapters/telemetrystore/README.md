# telemetrystore

The adapters behind the ports of `internal/api/telemetry`: client-telemetry batches and
aggregates, product feedback, CSAT, email preferences and announcements on Firestore
through `docstore`; the fleet beacon limiter on Redis; the unit's process-local metrics.
Every decision is in `internal/api/telemetry/rules`; this package reads, calls the rule and
writes what it returned.

Tests run on the Firestore emulator and a real Redis (`scripts/with-firestore.sh`,
`scripts/with-redis.sh`); none uses a fake store. On a host whose `java` is the macOS stub,
put a JDK on `PATH` or the Firestore tests skip.

| Rule | Python source | Test |
| --- | --- | --- |
| A batch is one transaction under the owner's deletion fence: rate, dedup, attempts, day and shard documents are read, `rules.PlanBatch` decides, and the written documents are the ones Python writes, field for field | `database/client_telemetry_ops.py`, `utils/client_telemetry/plan.py` | `TestAcceptStoresWhatPythonStoresForEverySequence` |
| A signal hour counts an owner once | `database/client_telemetry_ops.py` (`plan_hour_writes`) | `TestSignalHoursCountAnOwnerOncePerHour` |
| Days, their shards and the channel roster are read back for the aggregates route by equality queries on the field Python stores equal to the document id; an empty roster collection is unseeded, and the reserved id `__anchor__` is not read | `database/client_telemetry_ops.py` (`load_days`, `channel_roster`) | `TestAggregatesAreReadBackThroughDaysAndRoster` |
| No tenant write lands for an owner being deleted: batch, feedback, CSAT rating, dismissal and pending read return `docstore.ErrOwnerDeleting`; the opt-out succeeds silently and writes nothing (DESIGN D1, T2) | no Python equivalent | `TestAcceptRefusesAnOwnerBeingDeletedAndWritesNothing`, `TestTenantWritesRefuseAnOwnerBeingDeleted`, `TestUnitLeavesADeletingOwnerToTheShell` |
| Feedback is created once per `(uid, feedback_id)`; an identical repeat is the same event, a different one is a conflict; the target must be a live conversation of the caller | `database/feedback.py`, `routers/mobile_feedback.py` | `TestSubmitCreatesFeedbackOnceForATargetTheCallerOwns` |
| A recording target resolves through the caller's own binding and nothing else | `routers/mobile_feedback.py` | `TestSubmitResolvesARecordingThroughTheCallersBinding` |
| One CSAT rating per uid and platform, created and never overwritten; the stored configuration's threshold decides whether a comment is kept | `database/csat.py`, `routers/csat.py` | `TestRateStoresOneRatingPerPlatformAndAppliesTheConfiguredThreshold` |
| The opt-out updates only a user document that exists (DESIGN T1) | `utils/email/lifecycle.py:149-159` | `TestOptOutWritesOnlyToAUserDocumentThatExists` |
| Announcement lists are equality scans of the global collection; one announcement is read by its id field, or by reading the collection when a hand-edited document has none; a dismissal needs an existing announcement unless the id is a notice id; dismissed ids are read under the fence | `database/announcements.py` | `TestAnnouncementsAreListedDismissedAndReadFromTheStore` |
| The six operations that write a document with no tenant (seal, purge, enroll; announcement create, update, delete) return `ErrNeedsGlobalWrites` until `docstore` has such a transaction (`docs/ports/telemetry/requests/docstore-global.md`) | — | `TestWritesWithNoTenantAreRefusedUntilTheStoreHasThem` |
| The fleet limiter runs Python's reservation script on Python's key: twelve an hour per owner, a refusal does not count | `database/redis_db.py` (`_RATE_LIMIT_RESERVE_LUA`), `routers/fleet_telemetry.py:33` | `TestFleetLimiterAdmitsTwelveBeaconsAnHour` |
| Redis down is an unavailable-store error, never an admission | `routers/fleet_telemetry.py` | `TestFleetLimiterReportsRedisDownAsUnavailable` |
| Fleet series carry registry labels only; the process exposes exactly the registry's bound, which is under Python's `max_series` | `config/fleet_telemetry.py:53`, `utils/observability/fleet.py` | `TestFleetSeriesStayWithinTheRegistryBound`, `TestFleetBeaconAddsItsDeltasUnderRegistryLabels` |
| Home rows: one user-day per owner and day, the sum grows by what exceeds the owner's peak | `utils/home_rows_metric.py` | `TestHomeRowsCountEachOwnersDailyPeakOnce` |
| The product event is best effort and counted by outcome; with no sender it is `not_configured` | `routers/mobile_feedback.py` | `TestProductEventsCountEveryDeliveryOutcome` |
| The unit built on these adapters serves a batch, its aggregates, feedback and the unsubscribe write end to end | — | `TestUnitServesFromTheRealStore` |
| Built with no store, as `apid` builds it to print its routes, every operation reports the store unavailable and nothing panics | `cmd/apid/README.md` | `TestAStoreBuiltWithNothingOpenedReportsUnavailable` |

## Encoding

The telemetry documents (day, shard, attempt, rate, dedup, observation) have keys that are
data: series keys, counter names, shard ids. They are written and read as maps built by
`rules.DayDoc` and its siblings, which are the same functions the Python vectors are
compared against. The fixed-shape documents (feedback event, CSAT rating, dismissal) are
stored structs with `firestore` tags.

## Not here yet

- A transaction on documents that belong to no tenant: `requests/docstore-global.md`.
- A point read for those documents. Until `docstore` has one, `Store.row` reads a global
  document with one bounded equality query (the same document reads, more round trips:
  one query per day, per day's shards and per roster actor).
- The process metrics registry from apid's builder: `requests/builder-dependencies.md`.
  `cmd/apid/mount_telemetry.go` registers on a registry of its own until then.
- The PostHog sender for `ProductEvents`: `NewProductEvents(nil, …)` counts
  `not_configured`, which is what Python does without a key.
- The maintenance notice rule: `NoNotices` until the flags unit exposes it
  (`requests/omi-flags-port.md`).
