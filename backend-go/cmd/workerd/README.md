# workerd

Runs the Go queue worker process. The finalization kind is declared in the queue registry.
The ordinary handler joins the registry once its serving ports are present. The current
composition can opt into summary repair and the keyed notes gateway while the remaining
serving effects are pending.
Summary repair shares the Python scheduler's Firestore lease and writes wakes for the
existing enrichment dispatcher. Archive and retraction clients are wired when their
configuration is present. The retraction receiver must be deployed and workerd must
run with the configured OIDC invoker identity before explicit-merge dispatch can use it.

The health listener serves `GET /health` and `GET /ready`. Readiness requires the expected
Postgres migration checksums. The separate metrics listener serves `GET /metrics` for a
private scraper. Its stranded gauges count due jobs this replica cannot claim and give the
age of the oldest. Compare across replicas before concluding that a job has no capable worker.
A gauge whose database read fails or times out is left out of that scrape while every other
metric is still served, and the unpublished-session counts and customer-wait gauges come
from a once-a-minute pass, never from the scrape itself.

SIGTERM or SIGINT stops the listeners and calls `Workers.Stop` within the process shutdown
budget. The queue returns claims that have not reached a handler and cancels handlers already
running. A running handler that leaves a claim behind is recovered through lease expiry.
Lane B needs to provide a bounded drain and fenced handback API before enabling live families.

| Setting | Default | Unit or range |
| --- | --- | --- |
| `DATABASE_URL` | required | PostgreSQL URL with explicit host, user and database; TLS required except for loopback hosts |
| `FIRESTORE_PROJECT` | required | Google Cloud project ID |
| `FIRESTORE_DATABASE_ID` | `(default)` outside real production Firestore | Finalization docstore database. Real Firestore in `based-hardware` requires `omi-uc1`. The chart value `firestoreDatabaseId` sets it in prod (SCA-6184). |
| `ENCRYPTION_SECRET` | required | At least 32 bytes, per `crypt.Check` |
| `WORKER_QUIET_RECOVERY_ENABLED` | false | Drive due quiet wakes once the archive and ordinary serving handler are configured |
| `WORKER_FINALIZATION_GATEWAY_ENABLED` | false | Configure the keyed finalization notes gateway |
| `OMI_LLM_GATEWAY_URL`, `OMI_LLM_GATEWAY_SERVICE_TOKEN` | unset | Required when the keyed gateway is enabled. `LLM_GATEWAY_SERVICE_TOKEN` is the token fallback |
| `WORKER_SUMMARY_REPAIR_ENABLED` | false | Run the due-summary scan in workerd |
| `ENRICHMENT_MAX_AGE_HOURS` | 72 | Nonnegative hours, with zero disabling age-based scan phases |
| `WORKER_FINALIZATION_ARCHIVE_ENABLED` | false | Enable the read-only recording archive client independently of quiet recovery |
| `BUCKET_PRIVATE_CLOUD_SYNC` | unset | Required when the finalization archive or quiet recovery is enabled |
| `BUCKET_AUDIO_DERIVED` | unset | Optional regional recording bucket used when the archive client is enabled |
| `BUCKET_OBJECT_LAKE`, `OBJECT_LAKE_KMS_KEY` | unset | Both configure guarded offloaded transcript reads |
| `OBJECT_LAKE_READ_ENABLED` | true | Disable offloaded transcript reads independently of inline reads |
| `WORKER_MERGE_RETRACTION_ENABLED` | false | Provider retraction transport. Keep disabled pending cleanup authorization and the receiver in SCA-3545. |
| `WORKER_MERGE_RETRACTION_ORIGIN` | unset | Required HTTPS backend origin when provider retraction transport is enabled |
| `HEALTH_PORT` | 8080 | 1–65535 |
| `METRICS_PORT` | 9090 | 1–65535, distinct from health |
| `SHUTDOWN_SECONDS` | 25 | 5–300 seconds |
| `GO_BATCH_FAULT_POST_FENCE_STALL` | unset | Staging fault drill only: a duration in (0, 5m] that holds each upload admission after it passes the acceptance fence and before `COMMIT`. Startup refuses it unless `FIRESTORE_PROJECT=based-hardware-dev`, so production cannot set it. |
| `WORKERS` | 4 | 1–64 per replica |
| `LEASE_SECONDS` | 60 | 3–86400 seconds |
| `BACKOFF_BASE_MS` | 1000 | 1–86400000 milliseconds |
| `BUDGET_REQUEUE_SECONDS` | 2700 | 0–31536000 seconds |
| `GATE_TIMEOUT_SECONDS` | 1209600 | 1–31536000 seconds |
| `MAX_ATTEMPTS` | 5 | 1–1000000 claims |
| `DETERMINISTIC_MAX_ATTEMPTS` | 4 | 1–1000000 attempts |
| `RECONCILE_MAX_ATTEMPTS` | 20 | 1–1000000 attempts |
| `GO_BATCH_SESSION_BYOK` | `on` | `on` or `off`. Kill switch for session admissions whose signed owner proof claims BYOK funding; `off` refuses them with 403 |
| `GO_BATCH_KEEP_STAGED_AUDIO` | `on` | `on` or `off`. Settled chunks keep their staged source audio until the bucket lifecycle or a privacy purge removes it; `off` deletes it at settlement |
| `GO_BATCH_AUDIO_SAVER_KEY` | unset | Separate key of at least 32 bytes for the ownerless audio claim and the three owner-scoped audio routes only. Required for pull. |
| `GO_BATCH_SAVE_SESSION_AUDIO` | `on` | `pull` leases up to 64 owed sessions at a time to the saver, and sends a task only for those it hands back. With `on`, a published session asks Python to save its playable audio, one save at a time, again 15 minutes after a save that never answered. `off` asks for nothing: sessions stay owed and are asked for once it is on again. `omi_go_batch_session_audio_unsaved` counts them either way |
| `GO_BATCH_CHUNK_RECOVERY` | `off` | `retry` enables the extra try after two errors (10 h/24 h cap) without running the startup `CollectRecovery` full-table scan. `count` also counts older failures; a numeric recovery limit resends up to that many. `off` stops scheduling, reopening and granting it. |
| `GO_SESSION_CHUNKS_RETENTION_ENABLED` | on | One replica counts the settled `session_chunks` rows that are [past retention](#session-chunk-retention). It never deletes. `false`, `off`, `0` or `no` stops it. Chart value `intake.chunkRetention` |
| `GO_SESSION_CHUNKS_RETENTION_DAYS` | 21 | 14–3650 days since the row last changed. Less than 14 stops the start |
| `GO_SESSION_CHUNKS_RETENTION_BATCH_ROWS` | 500 | 1–1000 rows counted in one batch |
| `GO_SESSION_CHUNKS_RETENTION_BATCHES` | 5 | 1–100 batches per pass. Each reads at most 8 MB of the table |
| `GO_SESSION_CHUNKS_RETENTION_INTERVAL_SECONDS` | 300 | 10–86400 seconds between passes |
| `GO_SESSION_CHUNKS_RETENTION_PAUSE_MS` | 500 | 0–60000 milliseconds between batches |
| `GO_SESSION_CHUNKS_RETENTION_STATEMENT_TIMEOUT_MS` | 5000 | 100–30000 milliseconds. A lock wait stops after 500 ms, or at this limit if that is sooner |
| `GO_BATCH_REPEAT_CHECK_ENABLED` | `on` | `on` or `off`. A metered iPhone file waits to be counted until its owner's live recordings can show it is a repeat; `off` counts new files at settlement. Files already waiting still resolve |

Run `workerd migrate` with the migrator's Postgres URL before starting the worker against a
new schema. Use the [dev Helm chart](../../deploy/workerd) to render the migration Job and
the worker Deployment. The session privacy schema replays under a 500 ms lock limit, so
live writers win. The command pauses 5 s after a lost lock race and tries again until 80 s
have passed, then ends with `privacy_migration_lock_timeout`; run it again.

## Session chunk retention

The background pass walks `session_chunks` and only counts rows that
[nothing needs any more](../../internal/adapters/sessionstore/README.md#chunk-retention). Each walk adds its count to
`omi_go_batch_chunk_retention_rows_total{outcome="eligible"}` again, so divide the increase by the increase of
`omi_go_batch_chunk_retention_walks_total`. A restart begins a new walk. No setting makes the pass delete.

Deleting takes an operator command:

```bash
workerd session-chunks-retention              # counts and changes nothing
workerd session-chunks-retention --execute --batches 1
```

It reads `DATABASE_URL`. `--dsn` overrides that, but other users of the machine can see arguments, so do not pass a URL
with a password that way. `--days`, `--batch-rows`, `--pause-ms` and `--statement-timeout-ms` have the limits and defaults
above. `--batches` stops after that many batches, and 0, the default, reads the whole table. Only one command runs at a
time. It prints totals as JSON and never names a row. `complete` is false when a batch failed or the limit came first.

Production deletes of user data are on hold since December 25, 2026. Do not pass `--execute` there until the hold ends.
Deleted rows come back only from a database backup.

## Final try after two vendor errors

The leader checks up to 32 due uploads each minute, or 46,080 pieces per day.
A full rolling one-day budget stops the pass before any more Firestore reads.
Each piece can read five documents for visibility and policy (owner deletion
marker, owner, legal hold, conversation and claiming card), at most 230,400
per day. The deletion check also reads a card and tombstone for up to three
bindings over at most 16 hops. That gives a worst case of 4,654,080 document
reads per day **plus** one per distinct uncached overlapping claim marker
per check. Claim fan-out has no fixed limit in this reader. These are logical
reads for this pass only, excluding transport retries and vendor dispatch.

A final try refused before the grant counts as `before_grant` in
`omi_go_batch_extra_try_outcomes_total`. The piece stays failed and its
audio still counts against the rolling budget.

For rollback, set `GO_BATCH_CHUNK_RECOVERY=off` on all workers first. Keep
the current workers running until this read-only query returns zero, then
roll back. Older workers can reopen finished notes when flushing late words.

```sql
SELECT count(*) AS remaining
FROM session_chunks c JOIN sessions s USING (uid, session_id)
WHERE c.metadata->>'vendor_resend' = 'second_error'
  AND (c.state IN ('pending', 'reserved') OR c.result_revision > s.flushed);
```

## Session BYOK funding

With intake enabled, the production chart references apid's existing Redis host, port
and password and its Omi flag database. The worker must be able to read the flag
snapshot. Without Redis configuration the existing apid poller still covers completion.
After a successful commit the worker checks `receipt_long_poll` for the owner and
`Store.Finished` for the affected uploads. A transcript becomes visible on flush.
The worker writes `sync_receipt_done:{uid}:{job}` with value `1` for 3600 seconds
before publishing the handle on `sync_receipt_ready:{uid}`. Non-prod keys have the
stage prefix. The 500 ms budget covers the entire best-effort check and publish.
A failure increments `omi_go_batch_receipt_wakes_total{outcome="error"}` and cannot
change admission, accounting or settlement. Roll back the worker image and chart
together. The apid poller needs no change.

The session edge's owner proof is `base64(uid):expiry[:funding]`, signed with
`GO_BATCH_SESSION_EDGE_KEY`. Only an admission carries funding, and only
`platform` or `byok` is accepted. Funding is read from the signed proof and
stamped into each chunk's metadata. A request body that names funding is
refused with 422, and a retried chunk keeps its first decision.

BYOK is a funding exemption only, matching Python's batch route (David, 10-19:
"sync pre-recorded STT has never used a BYOK key"). Python validates the
owner's keys before it signs `byok`. No customer key reaches workerd, Postgres
or a vendor call; Modulate, Soniox and the GPU use managed credentials as they
do for platform chunks. A BYOK chunk is never held by platform entitlement
(no allowance deadline, claimable and authorizable while the tenant is held),
and is not added to `owner_usage`. Its own `paid` and `speech_seconds` remain on
the chunk row as cost evidence. GPU leases label it `funding: byok`.

| Rule | Test |
| --- | --- |
| Only a signed admission proof carries funding; unknown or malformed values are 401, and the kill switch makes BYOK 403 | `TestSessionOwnerProofBindsMethodAndPath`, `TestSessionBYOKKillSwitchParsesClosedValues` |
| Funding comes from the proof, never the body, and a retry keeps the first decision | `TestSessionAdmissionStampsFundingFromProofOnly` |
| GPU leases carry the admission funding | `TestSessionUnitCarriesAdmissionFunding` |
| BYOK chunks bypass the entitlement hold and owner metering; platform chunks keep both | `TestBYOKChunksBypassEntitlementHoldAndMetering`, `TestBYOKVendorAndExpiredGrantsAreNotMetered` in sessionstore |
| A six-minute vendor pass has 30 seconds for settlement before expiry, with one paid outcome | `TestVendorSettlementRacesExpiry` |
| Shutdown stops vendor claims and lets running calls finish and settle within the two `SHUTDOWN_SECONDS` phases. Lease expiry recovers a call that outlasts them. | `TestVendorCallFinishesAndSettlesAfterShutdownStarts`, `TestShutdownClaimsNothingFromAFreedSlot` |
| Soniox cleanup follows the committed transcript. Expiry and replay settle it once without another send. | `TestVendorReceiptSurvivesRelease` |
| Each Soniox file and transcription path is durable in `soniox_staging` before cleanup is armed; a pass that never releases is swept every 30 s. | `TestSonioxStagingIsDurableBeforeCleanup`, `TestSonioxSweepRemovesStrandedCopies` in speech |
| A settled chunk, completed or failed, keeps its staged audio and object reference. Conversation deletion and account erasure still remove it. | `TestSettledChunkKeepsStagedAudioUntilPurged`, `TestReplayedReceiptKeepsStagedAudio` |
| Reserved vendor sends use the managed key and refuse owner keys before any request, without leaking a key | `TestReservedSendsUseTheManagedCredential`, `TestReservedSendsRefuseOwnerKeysWithoutNetworkOrLeak` in speech |
| A Modulate chunk names its language to Velma-2 only when batch Parakeet cannot serve it and the owner's `single_language_mode` is exactly true (Python #28989). The preference read is fenced, answers from its last transaction attempt, is bounded at 750 ms, and fails open to auto-detect on `omi_fallback_total{component="stt_prerecorded"}`; Soniox chunks never read it. A deleting owner's chunk is neither authorized nor sent, and counts no fallback. | `TestLanguageGateMirrorsPythonSingleLanguageHint`, `TestLanguageGateDoesNotCountAnEndedCall`, `TestVendorSendsGatedLanguageHint`, `TestVendorSendsNothingForADeletingOwner`, `TestSingleLanguageNeedsExplicitTrue` and `TestSingleLanguageAnswersFromTheLastAttempt` in sessionstore |

## Release only — one Go Batch summary cohort (SCA-7612)

**Dispatch is held until Release applies 015 and 020 by `migrate-only`.** The command
publishes JSON only when its one `REPEATABLE READ READ ONLY` snapshot counts zero
deleted obligations for the window. A nonzero count returns `cohort unknown`; a
missing counter or ledger returns `cohort unavailable`. Both exit nonzero with
empty stdout.

Only Release may dispatch through the protected prod environment.
Merging the command alone does not enable measurement. Follow the rollout
lead's December 19 decision for this readback, even if other SQL access exists.

1. Wait for #29311 and the report to land. Release applies manual sessionstore
   015 and then 020 through `workerd-install` with
   `release_version=migrate-only:<rendered_sha256>` bound to the reviewed release
   identity. 020 refuses to apply without 015. Verify both receipts, then verify the serving
   Python consumers handle the outbox marker and report the first durable commit
   before installing enabled workerd. Confirm both ready replicas serve the
   admitted report image with intake measurement enabled, the projected
   `omi_image_revision` and the delivery receiver working. The workerd chart
   renders the `summary-cohort` Downward API volume only for enabled intake
   with `intake.summaryCohort=true`. The workflow refuses earlier or disabled
   deployments. The volume cannot attest to migrations 015 and 020. Verify the
   migration receipts separately. Missing columns fail the read with no report.
2. Choose a new whole-second UTC start S. Immediately before S record the
   actual Go Batch ramp value and revision, both serving pod image digests,
   and the serving `backend-sync` and `backend-integration` revisions and shares
   from Cloud Run `status.traffic`. Hold on mixed or unverifiable serving state.
   Confirm the 015 and 020 ledger rows for the [erasure coverage](#erasure-coverage)
   below. **Hold dispatch if either is missing.** Check prior dispatches and reserve
   S on SCA-7612 so nobody repeats it.
3. At or after S + 18 minutes, Release dispatches `gcp_backend.yml` on `main`
   **once** with `environment=prod`, `mode=workerd-summary-cohort`,
   `requested_by=Release`, `release_version=<YYYY-MM-DDTHH:MM:SSZ>` (S) and
   `workerd_digest=sha256:<64 lowercase hex digits>` from the serving image.
   Leave all other inputs at defaults. Approve only this original attempt.
   Watch sessions write latency and Cloud SQL CPU. Stop on either increase,
   timeout or failure. Never retry, poll the report or delete the window's
   uniquely named Job to repeat it. No interactive database or pod access.
4. The step summary contains one JSON array, published only when the same
   snapshot's `deleted_in_window` count is zero. Only then does workerd set
   `deletion_check_passed` to boolean `true` on every row. The workflow rejects
   the entire report if any row lacks that value, including output from older
   images. The count stays private. A nonzero count or missing counter stops
   the job without a summary. Use the array's common `cutoff` (database
   statement time). Repeat the pins at cutoff and check ramp history, pod
   rollouts and traffic changes throughout [S, cutoff], including moves that
   reverted between readings. Attach the JSON unchanged and both sets of pins
   with the run link to SCA-7612. A move, mixed revision or gap voids the
   window. Missing or inconclusive evidence means **unknown**, even if all
   counts balance. Resolve the cause and choose a fresh S.
5. Pipeline owns acceptance. Require coverage of the stable [S, S + 15 minutes)
   cohort, cutoff at least 180 seconds after its end, the expected external
   upload group and the serving digest's first 40 hex characters in every
   revision. For every row require
   `on_time + late + pending + terminal + unobserved = eligible`.
   Hold on missing coverage (including null revision), leakage or mismatch.
   Preserve all groups. Empty or failed means unknown.

The Job runs only `workerd summary-cohort <S>` with the existing runtime
database reference. It binds one RFC3339 UTC instant at PostgreSQL microsecond
precision and rolls back one `REPEATABLE READ READ ONLY` transaction (30s
statement, 2s lock timeout) holding two fixed reads: the cohort rows, then the
deletion counter. Roll back the report by withholding dispatch approval or reverting
this change. There are no report data writes to undo.

### Erasure coverage

Manual migration 020 (`020_summary_cohort_deletions.sql`, David's approval of
2026-12-20) gives the report its deletion evidence. It stores no owner, session
or conversation identifier.

- A statement-level `AFTER DELETE` trigger on `sessions` upserts one
  `(bucket_minute, n)` row per obligation minute in the same transaction as the
  delete. It covers the direct conversation and account purges and the
  `queue_erase_tenant` foreign-key cascade. The bucket is the deleted row's
  `summary_obligated_at`, else `LEAST(finished_at, last_chunk_at + 10 minutes)`,
  truncated to the minute.
- The reader adds exactly one fixed statement, `sum(n)` over every bucket that
  intersects [S, S + 15 minutes), in the report's `REPEATABLE READ READ ONLY`
  snapshot after the cohort rows. A deletion that commits between the two reads
  is invisible to both. This is the `deleted_in_window` count: any value other
  than 0 voids the window.
- The count is conservative. It includes every deleted session with a bucket in
  range, whether or not the cohort would have counted it, and for a start that
  is not minute-aligned it adds the rest of that first minute's bucket. A window
  is voided on a nearby deletion, never cleared by a missing one.
- A failed upsert fails the delete, and the purge worker retries it. Never
  interrupt erasure for this counter.
- Rollback, after reverting the reader: `DROP TRIGGER
  sessions_summary_deletions_count ON sessions`, then `DROP TABLE
  session_summary_deletions` (and the function), then the `schema_sessionstore` row.

`TestCohortErasureGap` starts with two obligations. After either purge path,
only one on-time row remains and all five counts reconcile to one; the same
snapshot counts one deleted obligation and the command writes no JSON.
`TestCohortDeletionCounter` covers the bucket expressions and the reader's
range. `TestCohortDeletionSnapshot` commits a deletion between the two reads.
`TestCohortDeletionMigration` covers the 015 precondition and the rollback.
`TestCohortDeletionNeverFailsPurge` holds both counter rows open while the
purge worker and a tenant cascade delete into them; both complete and are
counted.

A missing ledger row for 020 is still a hold: the volume cannot attest to it.
If available, the Cloud SQL `tuples_processed_count` delete metric remains an
optional cross-check. It is sampled with up to 165 seconds of delay and is not
acceptance evidence.

## Preflight

Run `workerd preflight` with the deployment's environment and service account before
starting a new rollout step. It validates the same configuration as the worker. It then
runs read-only probes, each bounded to 15 seconds and 45 seconds overall, for every surface
the environment turns on. It writes one JSON report to stdout. The report has a `verdict`
(`pass`, `fail` or `unverified`) and one entry per check with a `status` (`ok`, `failed`,
`unverified` or `skipped`) and a closed `cause`. It never prints tokens, keys, key lengths,
DSNs, bucket objects or remote error text. The exit status is zero only for `pass`.

| Check | Runs when | Probe |
| --- | --- | --- |
| `config` | always | `readConfig`, the same validation as serving |
| `postgres_queue_schema` | always | Queue migration checksums, as `/ready` |
| `postgres_session_schema` | `GO_BATCH_SESSION_EDGE_KEY` set | Session log and privacy schema readiness |
| `gcp_credentials` | erase, session, or no `FIRESTORE_EMULATOR_HOST` | Mints one ADC (Workload Identity) token and discards it |
| `firestore_erase_marker` | `ERASE_PORT` set | Reads `account_deletions/workerd-preflight-probe` in `ERASE_FIRESTORE_PROJECT`/`ERASE_FIRESTORE_DATABASE` |
| `firestore_session_marker` | session | The same read in `FIRESTORE_PROJECT`/`FIRESTORE_DATABASE_ID` |
| `gcs_session_staging` | session | Lists at most one name under the staging prefix and tests object create, get, delete and list permissions |
| `cloud_tasks_summary_queue` | session and summary dispatch set | `testIamPermissions` for `cloudtasks.tasks.create` |
| `vendor_modulate_key`, `vendor_soniox_key` | session | Presence only |
| `tls_erase_keypair`, `tls_intake_keypair` | `ERASE_PORT` / `INTAKE_PORT` set | Loads the key pair and checks the validity window |

Serving and preflight share session validation. Invalid edge, staging, compute, BYOK,
native record, vendor key or summary dispatch settings fail the config check before
any remote calls. Enabled sessions require both vendor keys.

`permission_denied` means the identity lacks a role. `permission_or_not_found` is the
summary queue answering with no permissions: Cloud Tasks reports a missing queue that way
(200, never 404), and the enqueue-only identity cannot call `queues.get` to tell the two
apart, so check the queue name first. `missing_credentials` means no usable identity, such
as a missing Workload Identity binding. `unverified` is a timeout, a dropped connection, a
Postgres server shutting down or restarting, or a transient remote fault, and says nothing
about the wiring. These probes never run from
`/ready`, so a Firestore, GCS or Cloud Tasks blip cannot take workers out of rotation.

| Rule | Test |
| --- | --- |
| Preflight probes only the surfaces the environment turns on | `TestPreflightSkipsSurfacesTheEnvironmentLeavesOff`, `TestPreflightProbesEveryConfiguredSurface` |
| Session checks apply the session runtime's own predicate before any remote call | `TestSessionConfigPreflightAndRuntimeAgree` |
| Failures map to closed causes and exit nonzero; transient faults are `unverified` | `TestPreflightReportsClosedCausesAndExitsNonzero`, `TestClassifyProbeSeparatesTransientFromWiringFaults`, `TestSessionSchemaErrorKeepsConnectionAndPrivilegeCauses` |
| Each probe is bounded even when a client ignores its context | `TestPreflightBoundsEachProbe` |
| The report never carries secrets, key lengths or remote text | `TestPreflightOutputLeaksNoSecretsOrRemoteText`, `TestPreflightInvalidConfigurationReportsOnlyAClosedCause` |
| Storage and Cloud Tasks probes are read-only | `TestStagingProbeIsReadOnlyAndNeedsObjectPermissions`, `TestSummaryQueueProbeOnlyTestsPermissions`, `TestPreflightMarkerReadWritesNothing` |
| Schema probes follow real migrations | `TestPreflightSchemaProbesFollowRealMigrations` |

## Rules

| Rule | Test |
| --- | --- |
| Invalid inputs are rejected without echoing sensitive values | `TestConfigRefusesInvalidSettingsWithoutEchoingInputs` |
| Remote database URLs cannot disable or downgrade TLS, while local loopback runs may disable it | `TestConfigRefusesInvalidSettingsWithoutEchoingInputs`, `TestConfigAllowsTLSDisabledOnlyForLoopback` |
| Configuration sets typed worker policy, and migration needs only the database credentials | `TestConfigReadsTypedPolicyAndSecrets`, `TestMigrationConfigUsesOnlyPostgresCredentials` |
| The health listener has no job or metrics route, and readiness follows the real schema and shutdown signal | `TestHealthRoutesAndReadinessFollowQueueSchemaAndShutdown` |
| Listener failures, context cancellation and a missed worker shutdown deadline are reported | `TestServeReturnsListenerFailure`, `TestServeReturnsCleanlyAfterContextCancellation`, `TestStopServersReportsWorkerShutdownDeadline` |
| Queue and PostgreSQL failures use closed log fields without remote error text | `TestReportQueueErrorUsesClosedClassification` |
| Queue observer metrics constrain all labels to declared values and `unknown` | `TestQueueObserverUsesOnlyDeclaredLabels` |
| The metrics listener counts real Postgres jobs that lack a local handler | `TestMetricsScrapeCountsJobsWithNoHandler` |
| Customer-wait gauges omit themselves before the first pass and serve the last background read, never a query during the scrape | `TestCustomerWaitCollectorServesLastBackgroundPass`, `TestCustomerWaitCollectorRefreshReadsCurrentCounts` |

## Keyed finalization notes gateway

Enable the gateway after all replicas support the keyed operations endpoint and
its retention policies. The adapter uses the original queue job creation time
for the 29-day POST cutoff. Retries recover by GET with the same job/step UUID.
A bare 404 is retryable and does not trigger fallback dispatch. The workerd
registry still requires the complete set of serving ports.

| Rule | Test |
| --- | --- |
| Default-off composition and explicit config | `TestWorkerdFinalizationGatewayIsOptIn` |
| F10. One notes POST across a lost response and a retryable bare 404 during recovery | `TestF10WorkerdRecoversNotesThroughKeyedGateway` |
| F10. The durable creation time enforces the paid replay cutoff | `TestF10WorkerdRefusesPaidSubmissionAtOriginalJobCutoff` |

## Session publication

Each workerd pass groups eligible sessions by time from capture end to latest
intake. Zero through ten minutes is fresh. Other sessions catch up. Each
group gets 16 attempts, with unused slots available to the other group.
Owners take turns within each group. At most four distinct sessions run at
once. A failed attempt waits 30 seconds before this replica tries again, and
the wait doubles with each failure in a row, to 15 minutes at most (10 to 15, spread by session). Success or
new text resets it. Retries run after first attempts, at most four a pass and
the longest overdue first, so failing sessions add at most one attempt to a
pass. A session another replica is publishing is skipped, not waited for.
The recording rollover delay remains ten minutes.

Discovery checks four windows of up to 128 sessions each. Two cover recent
intake and the oldest dirty results. A third walks unsummarized sessions by
intake up to the start of its sweep. This keeps new arrivals from delaying
the next sweep after a failed upload drains without a dirty clock. The fourth walks
session keys, including ties and later results on summarized sessions. It
advances past attempted and ineligible work but retains eligible overflow
for the next pass. A restart resets cursors,
owner turns and failure counts. The session revision, privacy checks, subject lock
and handback barrier still govern every attempt.

A conversation's ID is its session ID. If the create fails with no reply, later
passes look for the conversation. Finding none, five minutes after the attempt,
they renew the attempt and create it in the same pass. The attempt is never
cleared, because an older worker creates only for a session without one and makes
none of these deletion checks. The create reads the
session's tombstone and purge notice in its own transaction, so a deletion
cannot slip in between. A device upload saves the live recording it matched
before its first write; if that recording is deleted, the upload ends with it.
A device upload attempted before matches were saved is not retried. Firestore ends a transaction after 270
seconds, so the first write can no longer land by then. Attempts on a missing
conversation are spaced by how long it has waited, from 30 seconds to 15
minutes. This applies to external uploads. A shutdown starts no new attempt and
lets the current one finish within its four seconds.

An owner in the `no-server-text` cohort gets no recogniser, neither the GPU nor a vendor
([rules](../../../backend/docs/stt-cap-dispatch.md#owners-without-server-text)). The owner's membership is
read after a GPU claim and before each vendor send. The chunk then returns to `pending` with its attempt, for
up to an hour, or about 30 seconds on the GPU when the membership cannot be read. A reply to sound that had
already left is kept. `omi_session_server_text_checks_total{recogniser,outcome}` counts the checks.

Settlement refuses a result publication could not read. A stored one is left out
of its session, keeps its row in Postgres and counts on
`omi_session_firestore_operations_total{path="flush",operation="skipped_result"}`,
so the rest still publishes. A session with no readable result stays
unpublished. A wrong speech total is corrected from the words.

A session drained without text is closed as empty. Closing and joining take the
same row lock, so a joining chunk keeps the session open, and text that lands on
a closed one reopens it. A minute pass reopens external uploads that older workers
closed too early, 32 at a time, and the publish loop does the rest. A closed
session that was bound to a recording by device no longer knows which one. It
publishes only if every deletion since the audio arrived can be ruled out.
A deleted recording must start strictly after the upload ends. For old markers
without a start field, creation must be more than an hour later and no retained
donor may point to that marker. The same transaction checks redirects in groups
of up to 30 IDs until each donor has its own deletion record. Missing times,
possible merged sources and more than 64 retained markers keep the text hidden.
The check stops after 25 days because tombstones are kept for 30. The session keeps its
old attempt when it reopens, so after a rollback an older worker leaves it waiting
and a newer one can still publish it.

An upload can name a live conversation that no longer exists. The server removes one
that stayed empty and leaves no tombstone. After an hour without new audio the upload
gets its own conversation, unless a tombstone or purge notice names the missing one or
the recording is older than 25 days, when a tombstone may have expired. A manual merge
removes its sources without tombstones, so the upload also waits if the owner deleted a
merged conversation since the recording began, or if a deletion record can't rule that
out. A match saved by device keeps waiting.

`omi_go_batch_unpublished_sessions_over_1h{step}` counts sessions whose finished
text has waited over an hour: `create` has no conversation yet, `update` has one
that is behind. Refused owners and pending deletions are excluded. Only the leader
refreshes the gauge, and a former leader keeps its last value. The
`omi-go-batch-publication-waiting` alert therefore reads only the pod whose
`omi_go_batch_sampler_leader` is 1 and adds the two steps. It pages Go Batch on
Telegram when the total stays above 500 for 30 minutes, or when no leader has
reported for that long.

Use `omi_go_batch_publication_selected_age_seconds` by cohort for selection
age and count, and `omi_go_batch_publication_retry_deferred_total` for
deferred failures. Selection includes retries and initialization and does
not prove a transcript reached a conversation.

| Rule | Test |
| --- | --- |
| Failed writes wait while fresh and catch-up sessions progress | `TestPublishPassProtectsFreshAndRetriesAfterFailure` |
| A slow pass cannot let older failures monopolize one owner | `TestPublishSlowPoisonDoesNotStarveSameOwner` |
| Erasure leaves a peer intact and rejects stale replay after restart | `TestPublicationEraseRaceKeepsPeerAndRefusesStaleReplay` |
| Drained uploads retire beyond the recent intake window and the summarized archive | `TestPublishRetiresDrainedOutsideRecentWindow` |
| A session that fails after discovery is revisited during continuous intake | `TestPublishRevisitsLateDrainUnderContinuousIntake` |
| An idle class lends its slots and owners rotate | `TestPublishRotatesOwnersAndBorrowsVacancies` |
| A quiet owner progresses behind a failing prefix during fresh ingest | `TestPublishWalkReachesQuietOwnerDuringFreshIngest` |
| Failures in a row back off from 30 seconds to 15 minutes; a missing conversation by its age | `TestPublicationDelayDoublesPerFailure` |
| Sessions that fail together don't all retry in the same minute | `TestLongestPublicationWaitsSpread` |
| New text ends a failure's wait and count, but not a rollover's park | `TestPublicationHoldEndsWithNewText` |
| Fifty failing sessions delay a fresh one by one attempt at most, and none is dropped | `TestFiftyFailingSessionsDoNotDelayAFreshOne` |
| A shutdown during the first create does not cut it off | `TestShutdownLetsTheFirstCreateFinish` |
| Text unpublished for an hour is counted, without refused or deleted work | `TestUnpublishedSessionsGauge` |
| Handback waits for the exact outstanding revision, and a busy session is skipped without a failure | `TestPublishHandbackWaitsForSelectedRevision` |
| At most four concurrent subjects and 32 attempts | `TestPublishBoundsConcurrentSubjects` |

## Paid-plan release

`POST /internal/batch/session-paid-release` takes `{"key": ...}` under the session owner
proof. Any explicit `older` field returns 422, including false or null. Python calls it for an owner whose transcription is covered and signs the allowance decision in
`X-Omi-Allowance`. With it, `sessionstore.ReleasePaid` releases held and expired chunks up to that
allowance; without it, workerd reads the plan and releases nothing for an unpaid owner.
An expired chunk is reopened only while the bucket still has the exact copy its row names. A missing
copy stays failed, uncharged and counted as `gone` in the log; any other storage error is a 503.
The look-ups run before the release takes a lock, 512 a call, and `over_limit` counts the chunks left for the next one.
Only the temporary allowance hold qualifies. Event-based, legal, keep and unrecognized holds stay closed and count as `barred`.
A copy past the bucket's age rule counts only while that hold keeps it there, and only if it was written in the hours of
`lockedInDecember` (`sessionstore/cover.go`), whose uploads are locked for up to 60 days. The row does not know of the lock, so every
such chunk is looked up, for 59 days. Locked audio comes after the owner's other audio, which goes sooner,
until the last week of those 59 days, and the review lists its owner by when the lock ends.
A chunk is not released when a live recording already has the words of more than 2 s or a tenth of it: the app
streamed that audio live and sent it again as a file, and transcribing it would write the words twice. One with more
than 10 s that no recording has, or with more new than repeated audio, is released whole, so that this audio never waits for
the bucket to delete it. The rest is set aside: `failed`, with the repeated seconds in `metadata.already_recorded`, its stored copy untouched. Its upload still
answers `processing` with `batch_unit_held`, so the phone keeps its copy, does not send it again and does not show it as waiting for minutes, and no release takes it. Next to a chunk that does wait for minutes the upload answers `allowance_held`. Next to a
chunk that failed it reads as failed too, because the phone sends an upload again only once it is over.
A recording proves words only when every unit of its last seal landed with words (`capture_end.units_landed`, no
`record_transcription_empty`) and nothing came after that seal (closed, no open or failed upload, not partial, not
`retained_without_transcription_at`), and only for its exact `chunk_spans`: stored audio can still wait for allowance. It
proves them only for audio of the same `source` and iPhone (`client_device_id`): two phones can record the same minutes in
different rooms. An Android ID is a hash of the firmware label and phones of one model can share it, so Android audio is not
compared, nor is a chunk whose capture time is a guess or whose phone is unknown. One call makes 40 queries and reads 800 conversations, and always settles the oldest chunk; later ones are `over_limit`. The
log has the count, the repeated seconds and `left_seconds`, the audio in those chunks that no recording has. To give
one back on request, set its `already_recorded` to `0`: the next release takes it without comparing.
The Process button and a payment without a signed decision compare pending holds before release, as automatic releases do.
The button spends a finite allowance newest first. Paid work is paced oldest first. If the comparison fails or reaches its
limit, comparable files it missed stay held. The button returns `none` when all were repeats, or `waiting_choice` without
a receipt if an incomplete comparison alone prevented release. A payment that made no progress because of a failed
comparison returns 503 for retry. After progress, `over_limit` indicates more work.
`POST /internal/batch/session-cover-due` lists the owners to check, under the backend's identity. No index covers
failed chunks, so a call looks at the next `limit` owners (at most 200) after `after` and answers where to go on in `next`.
For each listed owner the query checks once whether all work through the sealed epoch has settled.
A drained epoch excludes expired chunks through that epoch. The release still checks ownership under lock.
The release answers `{"version":1,"state","chunks","seconds","reopened","over_limit","already_recorded"}`, 410 for an erased owner
or one being deleted (final: Python stops retrying) and 503 for a store or storage error. `omi_go_batch_paid_release_total{state}` counts the answers.
`"dry_run": true` answers the same, rolls the release back and is not counted.

| Rule | Test |
| --- | --- |
| Unpaid answers `unpaid`; a dry run answers without releasing; paid releases once; a retried key releases nothing; an owner being deleted or erased is 410 and keeps its parked rows; malformed bodies are 422; no proof is 401 | `TestSessionPaidReleaseRouteReleasesOnlyAfterThePlanIsPaid` |
| A sealed owner with many expired chunks advances the cursor within a bounded block budget. Retry resumes from the last completed page | `TestCoverDueSkew` in sessionstore |
| Covered: expired audio reopens once; racing calls charge once; a finite allowance releases oldest first within its limit; every fence holds | `TestCoveredReleaseReopensExpiredAudioOnce`, `TestConcurrentCoveredReleasesChargeOnce`, `TestFiniteCoverReleasesOldestFirstWithinTheLimit`, `TestAudioStaysClosedBehindEveryFence` |
| Expired audio needs its exact stored copy, read again under the lock; a storage error commits nothing and the same key succeeds later | `TestPaidReleaseReopensOnlyAudioTheBucketStillHas`; `TestExpiredAudioWithoutItsCopyStaysClosed`, `TestStorageFailureLeavesTheReleaseToRetry`, `TestExpiredAudioIsCheckedAgainUnderTheLock` and `TestExpiredCopyLookupsAreBoundedPerCall` in sessionstore |
| A copy past the age rule is reopened only while the bucket says that a hold keeps it, and after the owner's other audio | `TestALockedCopyOutlivesTheAgeRule`, `TestLockedAudioWaitsForTheRest` in sessionstore, `TestStoredFindsOnlyTheExactGeneration` in batchobjects |
| Audio whose words a live recording already has is set aside, not released or charged; a gap, more than 10 s of new audio, more new than repeated audio, another phone or source, an Android or unknown phone, a recording whose words are not all proven and a guessed time are not repeats | `TestReleaseSetsAsideOnlyAudioAConversationHolds`, `TestAudioOfAnUnknownTimeOrPhoneIsNotCompared`, `TestAFileWithMoreNewThanRepeatedAudioIsReleased` in sessionstore |
| The comparison is bounded per call and never blocks the owner's later audio | `TestRecordedLookupIsBoundedPerCall`, `TestRecordedQueriesAreBoundedPerCall`, `TestACrowdedHalfDayDoesNotBlockTheRelease` in sessionstore |
| Set-aside audio stays closed and held on the phone until an operator clears it, and does not keep the phone from resending a failed neighbour | `TestAudioSetAsideStaysClosedUntilAnOperatorClearsIt` in sessionstore, `TestAPhoneKeepsAudioThatWasAlreadyRecorded`, `TestARepeatedClipDoesNotKeepAPhoneFromResendingItsNeighbour` |

## What happened to a recording's audio

`POST /internal/batch/session-pieces` takes `{"conversation_id","source","client_device_id","start","end"}`
under the session owner proof and lists the owner's chunks that can hold audio of that stretch (at most a day)
of the capture clock: `{"version":1,"pieces":[{"key","start","end","state"}]}`. It only reads, and answers with
neither words nor audio. An erased owner answers `{"version":1,"gone":true}`. A stretch with more than 256
chunks, audio of other devices included, or more than 32 sessions answers `{"version":1,"too_many":true}`: ask
for a shorter one. There are no pages, because a chunk admitted between two pages could be missed.

`text`: the words are in the conversation. `silence`: admitted without speech, never recognized. `no_words`: came
back without words and with less than two seconds of measured speech, or its recognition failed for good with less
than one second of it. `speech_no_text`: came back without words although at least two seconds of speech were
measured; the phone keeps such audio. `working`: waits for recognition, allowance or writing. `failed`: ended
without a result. `unknown`: the chunk may hold this recording's audio, but its time is a guess, it belongs to
another conversation of the same device, it was aimed here and written to another conversation, it does not say
which device made it, its session was deleted, lost its live recording or has more than 256 chunks and still no
conversation, its words were withheld or cannot be read, a phone retry of it came back empty, its session was
closed with an old result that does not say whether it was written, or it is a native recording, which keeps a
corrected or translated line instead of the recognized words. A caller must neither skip nor resend audio on
`unknown`. A chunk of another device is not listed unless something named or aimed it at this conversation.

A hole in the list proves nothing, and the caller waits on it as on `unknown`. Audio whose capture time is a
guess is listed only where the guess falls, and rows that a privacy purge removed are not listed. The caller
checks deletions itself.

| Rule | Test |
| --- | --- |
| Every state; text counts only once written and readable; withheld words are not "nothing said" | `TestSessionPiecesNameWhatHappenedToEachPiece` |
| Silence without a session is listed; a card named by any chunk counts for its whole session; uncertain audio is `unknown`; another device is left out unless it was named or aimed here | `TestSessionPiecesKeepUncertainAudioApart` |
| Only the asking owner and only the stretch | `TestSessionPiecesReadOnlyTheWindowOfTheAskingOwner` |
| An answer is whole or refused, and fits the 64 KiB Python reads | `TestSessionPiecesAnswerWholeOrNotAtAll` |
| A long session without a conversation is `unknown`, and a crowd of sessions is refused | `TestSessionPiecesStopAtTooMuchToRead` |
| An owner with 50,000 chunks costs a bounded read of chunks, for each of the owner's recordings; the owner's older sessions are walked in the index, as admission does | `TestPiecesReadABoundedPartOfALargeOwner` in sessionstore |

## Whose voice is on a published piece

`POST /internal/batch/session-evidence` takes `{"keys","results"}`: 1 to 480 chunk keys, under the session owner
proof. Python's speaker step asks for the units it has no job for, because their lines came from here. The answer
is `{"version":1,"pieces":[{"key","state","conversation_id","capture_start","capture_end","audio_uri","privacy_generation","language","result_sha256"}]}`,
plus `result` when `results` is true. It only reads. An erased owner answers `{"version":1,"gone":true}`.

`ready`: its words are in the conversation and its staged audio is still there. `refused`: the owner, the session
or the conversation was deleted or is being purged, or cloud sync is or was off. `expired`: the audio was deleted, or its
deletion is scheduled. The last two answer with nothing but the key and the state. A piece that is unknown, belongs
to someone else, was withheld or is not written yet is left out. Results stop at 4 MiB but always include the first
one, so the caller asks again for the rest. Python checks privacy, deletion and cloud sync in Firestore as well.

| Rule | Test |
| --- | --- |
| The owner is recognised on a card built here, from this answer alone; both sides read one fixture | `TestSessionEvidenceMatchesTheAnswerPythonReads`, `TestPublishedLinesMatchTheCardPythonReads` in batchconv, `test_owner_is_recognised_on_a_card_go_built` in `backend/tests/unit/test_go_units.py` |
| Only the asking owner; nothing unwritten or withheld; deleted, revoked or expired pieces answer only their state | `TestSessionEvidenceShowsOnlyWhatItsOwnerMayStillUse` |
| Bad bodies are 422; a large answer keeps the first result and leaves out the rest | `TestSessionEvidenceBoundsQuestionAndAnswer` |

## Session cleanup and publication failures

Use `max by (kind) (omi_session_privacy_pending_age_seconds)` across replicas.
Account and conversation ages start at enqueue. Staging age starts when the
cleanup first came due and includes retries scheduled for later. Correct waits
(a legal hold, an account deletion that is not final, a live conversation that
needs its session back) are not late, so these ages leave them out. The existing
`omi_session_privacy_oldest_pending_purge_age_seconds` is their maximum.
A failed age read leaves the previous sample in place and does not stop the cleanup.

`omi_session_privacy_waiting_rows` and `omi_session_privacy_waiting_age_seconds`
report every unfinished cleanup by kind (`account`, `conversation`, `staging`,
`upload_part`) and by reason (`pending`, `held`, `owner_deleting`, `restore`,
`storage_error`, `unknown`). Each replica reports the same table, so take the
maximum. A handback to Python waits for every account and conversation row, for
any reason but `restore`. `POST /internal/batch/session-seal` with `"early": true` waits for those rows
only, not for transcription or publication; without the field its answer is unchanged.

`omi_session_privacy_purge_failures_total` counts failed age reads and failed
cleanup rows by stage (`age_read` or `cleanup`) and cause. Correct waits are not failures.
`omi_go_batch_publication_failures_total` counts deferred publication attempts
by cause. A failed flush also logs its session kind, protection level and
`never_flushed` (no session revision acknowledged yet). A live conversation can
already have text even then. The level comes from the session and can differ
from the current document. Handoffs and erased or absent sessions are excluded. Neither counter
measures distinct owners or proves that objects remain in storage. The existing
`size` cause covers Firestore limits (`size_limit=document_1048576` and
`size_limit=field_1048487`) and local checks before any write
(`multipart_prepare` for encoding or validation and `multipart_budget` for a
document or transaction budget). Each failed attempt also logs
`go_batch_publication_failed` with its cause, the chunks and stored result bytes
it read, and how many revisions the conversation lags, never an identifier or
text (`TestPublicationFailureLogNamesCauseAndSizeOnly`, `TestFailedFlushReportsItsSize`).

`omi_go_batch_publication_size_sessions` counts distinct sessions in this
replica's retry cache at the start of a publication pass whose latest failure
was a size rejection. The disjoint bins separate `native_record` from other
kinds and split both by `never_flushed`. Failures without classification
are in the unknown bin. Sum bins within one replica only, and report the
unknown count with either fraction. Do not sum replicas. A session last seen by another
replica can linger for an hour after its retry deadline. Restarts clear the
cache. This measures sessions, and cannot identify distinct conversations.

An oversized transcript keeps its place in the retry schedule when more words
arrive, since they cannot make it smaller. Other failures start again with new words
(`TestPublicationHoldEndsWithNewText`, `TestOversizedHoldOutlastsNewText`).

`omi_go_batch_capture_to_text_seconds` measures the end of the sound to its first
words in the conversation, with Python's `omi_batch_pipeline_capture_to_text_seconds`
buckets. `arrival` is `on_time` (at most 10 minutes old when received), `late` (6 hours)
or `backlog`. Silence, estimated clocks, words added after an explicit Finish and
pieces still waiting are not observed.

## Compute route metrics

Set `GO_BATCH_ROUTE_METRICS_ENABLED=true` on both workerd and apid to measure
arrivals. Unset disables the metrics and the extra SQL query. Sum rates of
`omi_go_batch_route_chunks_total` by route and outcome across both services.
`admitted` counts newly committed non-silent chunks, `settled` counts successful
compute settlements including recovered receipts, and `failed` counts terminal
compute reports. Expiry and privacy fences can also reduce depth.
`omi_go_batch_interrupted_chunks_total{route,cause,outcome}` counts vendor sends
without a transcript and grants whose worker was lost. `outcome="failed"` is a
chunk with no attempt or resend left; its row keeps the cause as `failure_reason`.
`omi_session_vendor_deletion_checks_total{stage,outcome}` counts the deletion checks
around each vendor send. `send_blocked` is speech of a deleted card that is not cut from
its recording yet, `span_overlap` a chunk that a cut covers in part, `span_unknown` a cut
that cannot be compared with the chunk because its bounds or the capture clock are not
usable, and `invalid_binding` a broken merge chain. Ordinary sends wait for another check.
For a final try, `send_blocked` also includes a definitive policy or binding refusal.
The worker drops any reply immediately. `unavailable` is a check that could not be read.

Use **max** across workerd replicas for the database-wide gauges under
`omi_go_batch_route_`. Compare `pending` plus `reserved` with arrival and
settlement rates. Pending includes parked work. `oldest_runnable_age_seconds`
measures time since intake of the oldest eligible chunk. `active_leases`
counts unexpired reservations, including external GPU leases. The elected
replica samples these four gauges once a minute; the others export none, and a
sample older than three minutes is withdrawn.

The same leader independently samples `omi_go_batch_foreground_claimable_ready_units`
once a minute. Both freshness classes count if capture was trusted and at most
15 minutes old at intake. The GPU duration ceiling tracks the worker chart's
3,600 seconds. The count saturates at 1,024. If 4,097 candidates cannot establish
the capped count, or the query fails, `omi_go_batch_foreground_claimable_refreshed_at_seconds`
does not advance. Both gauges disappear at three minutes. A successful empty
sample reports zero. These gauges are for comparison only.

Sum local Soniox and Modulate `slots_in_use`, and use the rate of
`slot_seconds_total` for average busy slots over a window. Both include claim
time. `http_429_total` includes retries and polling. GPU workers pull leases
externally, so workerd cannot observe their physical slots or HTTP responses.

## Cohere GPU lane

With an active `batch_cohere_lane` rule in the Omi flag store and migration 031 installed, an upload chunk that
Python gave to a vendor starts on route `cohere` instead (`cohere_lane.go`). `metadata.cohere_fallback` keeps the
vendor. A worker asks for this lane with `"route":"cohere"` in its pull; a pull without `route` returns Parakeet
work only, and any other value is refused. Every end except a transcript gives the chunk to its vendor once.
[Runbook](../../../backend/docs/runbooks/batch-vendor-routing-capacity.md#cohere-gpu-lane).

## Native recording sessions

`GO_BATCH_SESSION_NATIVE_RECORD` is `on` or `off`; unset or empty is `off`.
Startup and `workerd preflight` refuse any other value. While it is off, the
session admission route admits external uploads exactly as before and answers
403 to a well-formed `native_record` or `wal` admission. Malformed record
evidence is 422 whatever the setting: an unknown `kind`, `record_ranges` or
`finish` on an external upload, a record kind without ranges, a `finish` on a
kind other than `native_record` or naming no listed seal, or a native chunk
without a trusted conversation target.

When it is on, admission passes `kind`, `record_ranges` and `finish` to the
session log. A `native_record` session binds the recording conversation it
names and replaces each settled chunk's span through
`batchconv.ReplaceRecord`; other kinds publish on the existing session path.
A finished, drained recording publishes without the debounce, and a promotion
pass records its Finish once the published revision covers every chunk, so it
summarizes without the idle wait. A replacement that needs a rollover writes
nothing, leaves the revision unpublished and is parked for ten minutes
(`omi_go_batch_session_steps_total{phase="publish",outcome="handoff"}`).

| Rule | Test |
| --- | --- |
| Default off; closed values at startup and in preflight | `TestNativeRecordGateIsClosedValuedInConfigAndPreflight` |
| Record kinds refused while off; external uploads unchanged; malformed evidence is 422 | `TestSessionAdmissionRefusesRecordKindsWhileOffAndKeepsExternalUploads` |
| Admission, settlement, replacement without the debounce, one promotion | `TestNativeRecordPublishesWithoutDebounceAndPromotesOnce` |
| A newer Finish or a reseal reopens promotion; an older one is ignored | `TestNativeFinishOrderingReopensPromotionOnlyForNewerFinish` |
| A rollover writes nothing and is parked | `TestNativeRecordRolloverParksWithoutAnyWrite` |

## Ordinary sync finalization status

Fresh ordinary sync admission uses the Python rollout cohort and its durable
pending pin. The worker registers `POST /internal/finalization/sync-admission`
when the serving reference is configured and the deployment supplies
`WORKER_SYNC_FINALIZATION_CONTROL_AUDIENCE` and
`WORKER_SYNC_FINALIZATION_ADMISSION_CALLER`. The Python producer uses the same
audience and `WORKER_SYNC_FINALIZATION_CONTROL_ORIGIN`.

An operator deployment can supply `WORKER_SYNC_FINALIZATION_OPERATOR_CALLER`
instead of the admission caller. The handback route requires the exact parked
queue epoch for interrupted notes. Workerd looks up the committed v2 gateway
receipt before advancing the owner epoch. Python resumes from the original job
and source revision using the existing sync outbox.

Set `WORKER_FINALIZATION_STATUS_AUDIENCE` on both workerd and the Python API,
`WORKER_FINALIZATION_STATUS_CALLER` on workerd to the Python service account email,
and `WORKER_FINALIZATION_STATUS_ORIGIN` on the Python API to the private HTTPS
workerd origin. Before opening admission, verify that the Python API can call
`POST /internal/finalization/status` for a bound job. The private route reports
queue state and failed attempts. The public route keeps its existing response fields.

## Private account erase listener

The erase listener is off by default. Configure `ERASE_PORT` on a distinct private port,
`ERASE_AUDIENCE`, `ERASE_CALLER_SUBJECT` with the deletion executor's numeric Google service
account subject, and `ERASE_TLS_CERT` and `ERASE_TLS_KEY` with mounted TLS files. Route it only
from the authenticated deletion executor. Set `ERASE_FIRESTORE_PROJECT` and
`ERASE_FIRESTORE_DATABASE` to the deletion executor's authoritative data plane project and
database. Use `(default)` explicitly for the default database or the configured named ID
(for example, `staging`).
It returns an acknowledgement for the matching armed generation and claim only after the
queue-only erase commits. `TestEraseRequiresAuthenticatedArmedGenerationAndCommit` covers
the listener's acceptance and acknowledgement conditions.

The endpoint depends on Lane B's queue-only operation and read-only marker reader. See
[the deletion rollout](../../docs/account-deletion-erase.md) for activation and rollback.

## Audio, publication and age metrics (SCA-10339)

Counters count once per committed row change, after commit: a repeated upload, a duplicate
settle, a replayed receipt and a repeated expiry sweep add nothing. A process that dies between
commit and increment loses the event and never repeats one. They use Python's names, labels and
seconds. Tell the engines apart by `job`, not cluster: Go is `prod-omi-workerd` (admitted audio also
`prod-omi-apid`); Python's vendor-attempt and admitted series are Cloud Run
(`omi-cloud-run-application-metrics`) and its completed audio is the GKE worker
`prod-omi-batch-pipeline-worker`. A query without a job selector adds both engines, with no
overlap: each Go chunk is counted only here. Queries that must stay Python-only carry a job
selector (the Firestore reads-per-audio-hour alert and recording rule); the Soniox hour alerts add
a Go term.

| Metric | Labels | Meaning |
| --- | --- | --- |
| `omi_batch_pipeline_vendor_attempt_audio_seconds_total` | `provider` (modulate, soniox), `outcome` (ok, empty_validated, abandoned) | Capture seconds of paid vendor attempts when they end. `abandoned` is a paid attempt that failed or whose authorization expired, also when the chunk then goes to the other vendor. A refused send that was never paid and a resumed Soniox job add nothing. |
| `omi_batch_pipeline_completed_audio_seconds_total` | `outcome` (success, silence, no_recoverable_speech) | Seconds of chunks the GPU completed. Python's counter covers its GPU worker's own queue and never the units that worker leases from workerd. Vendor completions and silence found at admission add nothing. |
| `omi_batch_pipeline_correctness_audio_seconds_total` | `event` (admitted, failed) | Seconds of newly inserted chunks, and of chunks that failed on a settle, a terminal GPU failure or an expired paid reservation. Not counted: privacy fences, allowance expiry and engine seals. |
| `omi_go_batch_held_audio_seconds`, `omi_go_batch_held_audio_truncated` | none | Leader only. Seconds parked for allowance or funding; a lower bound while truncated is 1 (500,000 rows read). |
| `omi_go_batch_oldest_age_seconds` | `stage` (unpublished_session, ready_chunk, held_chunk) | Leader only. Age of the oldest session the publisher owes, oldest claimable pending chunk, and oldest held chunk. 0 when none waits. |
| `omi_go_batch_age_observed_at_seconds`, `omi_go_batch_age_samples_total{outcome}` | | Leader only. Time of the last good age sample, and attempts. The age series disappear after three minutes without a sample. |
| `omi_go_batch_sampler_leader` | none | 1 on the one replica holding the Postgres advisory lock (keys 1651733353, 1) that runs the publication and age samples. |
| `omi_go_batch_unpublished_sessions_over_1h` | `step` (create, update) | Sessions waiting over an hour for publication. |

The age queries are index range reads that stop at their first match.
