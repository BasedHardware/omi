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
| The aggregates route reads a validated day through TelemetryDay and its shards through TelemetryDayShards, and roster entries through ReadGlobal; an empty roster collection is unseeded, and the reserved id `__anchor__` is not read | `database/client_telemetry_ops.py` (`load_days`, `channel_roster`) | `TestAggregatesAreReadBackThroughDaysAndRoster` |
| No tenant write lands for an owner being deleted: batch, feedback, CSAT rating, dismissal and pending read return `docstore.ErrOwnerDeleting`; the opt-out succeeds silently and writes nothing (DESIGN D1, T2) | no Python equivalent | `TestAcceptRefusesAnOwnerBeingDeletedAndWritesNothing`, `TestTenantWritesRefuseAnOwnerBeingDeleted`, `TestUnitLeavesADeletingOwnerToTheShell` |
| Feedback is created once per `(uid, feedback_id)`; an identical repeat is the same event, a different one is a conflict; the target must be a live conversation of the caller | `database/feedback.py`, `routers/mobile_feedback.py` | `TestSubmitCreatesFeedbackOnceForATargetTheCallerOwns` |
| A recording target resolves through the caller's own binding and nothing else | `routers/mobile_feedback.py` | `TestSubmitResolvesARecordingThroughTheCallersBinding` |
| One CSAT rating per uid and platform, created and never overwritten; the stored configuration's threshold decides whether a comment is kept | `database/csat.py`, `routers/csat.py` | `TestRateStoresOneRatingPerPlatformAndAppliesTheConfiguredThreshold` |
| The opt-out updates only a user document that exists (DESIGN T1) | `utils/email/lifecycle.py:149-159` | `TestOptOutWritesOnlyToAUserDocumentThatExists` |
| Announcement lists are equality scans of the global collection (`docstore.ScanGlobal`); one announcement is read by its document id, whatever its id field says; a dismissal needs an existing announcement unless the id is a notice id; dismissed ids are read under the fence | `database/announcements.py` | `TestAnnouncementsAreListedDismissedAndReadFromTheStore` |
| Operator changes use global transactions. The seal and purge recheck current state, and announcement create refuses an existing id. | `database/client_telemetry_ops.py`, `database/announcements.py` | `TestGlobalMaintenanceCommitsTheSealPurgeAndEnrollment`, `TestAnnouncementAdminWritesCreateUpdateAndDelete` |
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

- The process metrics registry from apid's builder: `requests/builder-dependencies.md`.
  `cmd/apid/mount_telemetry.go` registers on a registry of its own until then.
- The PostHog sender for `ProductEvents`: `NewProductEvents(nil, …)` counts
  `not_configured`, which is what Python does without a key.
- The maintenance notice rule: apid reads it from the flag store (`cmd/apid/telemetry_notices.go`);
  `NoNotices` is for a binary with no flag store.
