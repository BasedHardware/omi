# Postgres session log

| Rule | Test |
| --- | --- |
| Concurrent retries share one chunk. Tenant scopes cannot read or write each other's chunks. | `TestAdmitIdempotentAndOwnerScoped` |
| VAD silence records a receipt without a session or work for compute. | `TestSilentIntakeRecordsWithoutCreatingSession` |
| A silent GPU handover returns unused seconds to held recordings in the charged month. | `TestSilentGPUHandoverReleasesHeldAudio` |
| One SQL grant authorizes paid compute. Settlement accounts for a chunk once. | `TestPackedClaimAndOnePaidGrantAfterLostResponse` |
| With backfill slots, a foreground or fresh native claim can pull earlier eligible parts of its own recording. Unrelated late work waits for an aged turn. | `TestNativeClaimOnlyPullsEligiblePredecessors` and `TestSplitNativeRecording` in workerd |
| With backfill slots, one claim in four per route (`agedTurnEvery`) seeds from a class below fresh foreground work: foreground non-fresh, then late fresh, then late non-fresh, in rotation. A steady stream in one class cannot starve the others on GPU or vendor routes. An empty aged turn falls back to the fresh-first order. Each aged seed fixes both priority keys and walks the same index. | `TestAgedTurnClaimsEveryLowerClassUnderFreshArrivals`, `TestSessionPollPlans/aged*`, `TestClaimPlan` |
| A lost grant without a receipt goes back to pending: a GPU chunk with the failure backoff while it has attempts left and then to the vendors, a vendor chunk once, to the other vendor. The last one settles as failed, once, with `failure_reason` in its metadata. | `TestExpireAuthorizedSettlesPaidFailureOnce`, `TestLostGPUWorkerRetriesWithBackoffThenGoesToAVendor` and `TestLostVendorCallsStillSendAtMostTwice` in workerd |
| A chunk gets at most two vendor sends in its life, counted on its row. `owner_usage` meters a chunk once, when it completes, never for a failed or repeated send. A paid Soniox job cut off by shutdown is saved on the row and resumed, not bought again. A chunk waits out an allowance hold before its second send. A deleted or refused chunk is never sent again. | `TestFailedVendorSendGetsOneMoreFromTheOther`, `TestDeletedOrRefusedAudioIsNeverResent`, `TestShutdownRecordsACallItCutsOff`, `TestAllowanceHoldStopsTheSecondSend` in workerd |
| A refused owner cannot admit or compute, and previously issued reservations are revoked. | `TestDeletionGraceStopsAdmissionAndComputeAndRevokesReservations` and `TestWorkerPurgesRefusedStaging` in workerd |
| Admission requests with the same chunk manifest append to one receipt. | `TestSessionAdmissionAppendsToOneHandleAcrossRequests` in workerd |
| An upload may name held chunks as covered (SCA-10803): the edge proved its samples identical to them and sends no audio for them. The receipt follows those chunks. Only an already transcribed (`complete`) ordinary upload of the same epoch, not reopened by a phone retry, in a session `visibleSession` admits, can be covered; audio still being transcribed is sent whole. Otherwise, or when workerd already has one of the upload's own pieces, the whole admission is refused with `covered_changed` and the edge sends the audio again. `RepeatCandidates` offers only the same owner, device, source, lock and privacy generation, with a trusted clock. A retry whose receipt exists gets `RepeatReceipt`, that receipt's own pieces in any state, so it is cut the same way without stored audio and its failed audio can be transcribed again. | `TestRebundledFileIsNotTranscribedTwice`, `TestRepeatOfAudioStillBeingTranscribedIsSentWhole`, `TestOnlyTranscribedAudioIsCovered`, `TestHiddenSessionsAreNeverCovered`, `TestRepeatChainCoversEachHeldPiece`, `TestRepeatCandidatesKeepTheirScope`, `TestRepeatOfDeletedRecordingIsRefused`, `TestRepeatCannotCoverUncommittedAudio`, `TestRepeatRetryKeepsItsReceipt`, `TestRetryOfAFailedUploadIsCutByItsOwnReceipt`, `TestReceiptBeforeCommitAndAfterAPurge`, `TestTrimmedUploadIsRefusedWhenItsNewPieceIsAlreadyKnown`, `TestSessionRepeatAdmitsAnUploadOfOnlyHeldAudio` in workerd |
| An upload poll reads its tenant's chunk states and original file count. | `TestSilentUploadStatusIsTerminalAndTenantScoped` |
| Long polls wake when a retry lacks a committed result revision and the direct poll reports failure. | `TestFinishedWakesForRetryWithoutCommittedRevision` |
| An upload poll (`Status`, `Finished`) reads only its upload's chunks through `session_upload_lookup`, never every chunk of the owner, and every tenant-scoped read probes `queue_tenants` by key: its `uid` has the database collation, `session_chunks.uid` has `"C"`, so it is compared with the parameter or an explicit `COLLATE "default"`. | `TestUploadStatusPlans` |
| Out-of-order completions publish in capture order. Idle summary runs once for the words it covers. A deleted conversation stays absent. A parked free-plan chunk opens no placeholder until released. | `TestSessionPublicationAndSummaryOnPostgresAndFirestore` in workerd |
| Words that reach an uploaded conversation after its notes were requested reopen the request in the flush that stores them, 10 quiet minutes later and at least 30 minutes after the last such request. Silence, failures, refused words and repeated settlements reopen nothing. The fifth late request is the last: later words stay in the transcript only, and `summary_disposition='late_capped'` marks the session. `summary_attempts` counts the late requests that the outbox took, not refused ones or words that join a run which waits for the daily limit. A reopened session holds an epoch seal only until its request. | `TestLateWordsAskForNotesOnceAfterTheQuietPeriod`, `TestOnlyNewWordsReopenNotes`, `TestLateNotesAreSpacedAndLimitedPerConversation`, `TestWordsThatMakeNoLateRequestAreNotCounted`, `TestReopenedNotesDoNotCrowdOutNewSessions` in sessionprivacy, `TestLateWordsReachTheNotes` in workerd |
| Kinds never share a session: capture-gap binding joins only the chunk's kind, a conversation target belongs to one kind, and a chunk key cannot be replayed as another kind. Record kinds carry sealed ranges that hold every chunk; only a native recording carries a Finish. | `TestRecordKindsKeepTheirOwnSessionsAndEvidence` |
| A later Finish revision or reseal replaces the Finish and reopens its promotion; an older offer is kept out; a same-revision conflict is refused. A promotion is recorded once. | `TestNativeFinishIsOrderedAndPromotionIsRecordedOnce` |
| A finished, drained recording publishes without the debounce and summarizes once its promotion is recorded. | `TestFinishedRecordingPublishesAndSummarizesWithoutIdle` |
| Seconds left in a month go to the oldest held chunks, after an upload that brought a decision and after a settlement, in the month that either was charged to. A chunk whose audio a conversation already has is set aside and never charged. | `TestAnUploadDoesNotChargeHeldAudioThatAConversationHas`, `TestASettlementDoesNotChargeHeldAudioThatAConversationHas`, `TestHeldAudioStaysHeldWhileItsRecordingsCannotBeRead`, `TestALongRepeatDoesNotKeepOtherHeldAudioWaiting`, `TestAnExpiredHoldDoesNotKeepOtherHeldAudioWaiting`, `TestHeldAudioIsReleasedInTheMonthOfTheDecision` |
| `ReleasePaid` reads the plan itself and releases only a paid owner's held chunks, through `ProcessHeld`'s statement, oldest first at `PaidReleaseRate` seconds of audio per second. An unpaid owner gets `unpaid` with no receipt. A repeated key releases nothing; a new key finds `none`. `ProcessHeld` (rate 0) still releases everything at once. A dry run runs the same statement and rolls it back, writing no row or receipt. | `TestReleasePaidPacesOnlyAPaidOwnerOnce`, `TestLifecycleOnDemandAudio` |
| A BYOK-funded chunk (metadata `funding: byok`) is not held by platform entitlement and is not metered in `owner_usage`; a platform chunk in the same session keeps both. | `TestBYOKChunksBypassEntitlementHoldAndMetering` |
| Releasing a backlog counts its speech toward usage without adding it to fresh speech. | `TestProcessedSecondsComeOffOnce` |
| BYOK vendor settlements and expired BYOK grants keep their paid mark but add no owner usage. | `TestBYOKVendorAndExpiredGrantsAreNotMetered` |
| Only a committed backfill manifest has a receipt. A sealed epoch preserves it and a second owner cannot read it. | `TestBackfillReceiptSurvivesReplayAndSeal` |
| Journal leases expire independently of account policy. Generation zero is fenced and adjacent ordinary speech remains in its own session. | `TestJournalClaimAndGrantRecheckGenerationZero` |
| Only the original journal work owns projected speech. Pending results withhold usage and failed or reused chunks contribute zero. | `TestJournalUsageOnlyChargesInsertingWorkAfterProjection` |
| A Soniox staging path waits out the vendor lease, then goes to one sweeper per 15 minutes until its DELETE is confirmed. Rows hold no owner, so erasure keeps the duty. | `TestSonioxStagingWaitsForItsPassThenRetriesUntilForgotten`, `TestSonioxStagingOutlivesTheVendorPass` in workerd |
| `PromoteFinished` promotes only a finished recording whose latest revision is published with every chunk settled, and only under its current Finish. | `TestNativeRecordPublishesWithoutDebounceAndPromotesOnce`, `TestNativeFinishOrderingReopensPromotionOnlyForNewerFinish` in workerd |
| A chunk whose allowance hold ran out starts again when its audio is uploaded again. It takes the new copy, route and metadata, keeps its session and recording binding, and gets one new allowance decision with the rest of that upload. A stored copy under a hold is reused, and the new wait runs from this upload. A chunk whose stored copy is gone when a vendor worker reads it ends like an expired hold, gives its reserved minutes back, and may be sent again. A failure for any other reason keeps its state. | `TestExpiredHoldIsTranscribedWhenSentAgainWithMinutes`, `TestExpiredHoldIsHeldOnceWhenSentAgainWithoutMinutes`, `TestResendKeepsOtherFailuresOfHeldAudioClosed`, `TestAHeldCopySentAgainIsTranscribed`, `TestAHeldCopySentAgainWithoutMinutesGetsItsFullTime`, `TestAHeldCopyThatIsGoneMayBeSentAgain`, `TestAReplacedCopyIsNotTakenForGone` in workerd |
| Tombstoning a deleted session settles its unclaimable pending chunks and expired unauthorized reservations, `Release` settles chunks of already-deleted sessions directly to `failed`, and `SealEpoch` settles any pre-existing orphaned deleted-session chunks while still waiting on active/authorized leases and unfinished privacy purges. | `TestSealEpochSettlesOrphanedDeletedSessionChunks` |
| `SealEpochEarly` reports the receipts final without waiting for chunks, sessions or summaries, which finish in the sealed epoch. An unfinished purge still holds them back. A recording-policy refusal may seal; a deletion may not. | `TestEarlySealHandsOverReceiptsWhileTheEpochFinishes`, `TestEarlySealKeepsPrivacyRefusals`, `TestEarlySealReportsAFinishedDeletion` in workerd |

## Playable audio

A session owes a save of its playable audio while `sessions.audio_retry_at` is set. Publishing a piece without saved
audio sets it and asks Python for a save, unless one is already out: later revisions wait for its answer, and a save
that never answers is asked for again after 15 minutes. Which pieces a save gets depends only on
`session_chunks.audio_state`, never on capture time, so a piece that finishes late or moves to another session is
included. NULL is a piece no save has settled. A conflict is not retried on a timer: comparing the same two pieces
again gives the same answer.

A piece due for erasure (`staging_purge_at`) or without an object (erased) is never given to a save, also not after its
owner switched storage on again. Its words can't turn the conversation's cloud sync on either, whatever a save that was
still out answers. The erasure settles it as `sync_off` (`TestAPieceDueForErasureIsNotSavedOnceStorageIsOnAgain` in
workerd).

| `audio_state` | Meaning | Asked for again |
| --- | --- | --- |
| `saved` | Stored, or already there with the same start, length and content. Where a stored object is proven to be the first part of the piece, only the rest is added | No |
| `no_words` | The piece contributed no text | No |
| `no_retained_text` | None of its text is in the conversation | With the session's next save |
| `conflict` | Its name holds audio that is not proven to be the same or its first part. It is left alone | With the session's next save |
| `row_sync_off` | The conversation's own row has cloud sync off, so it could not be played there. A save corrects an off that only an old summary wrote. Also a conversation that is hidden as from before pairing | With the session's next save |
| `unlisted_card` | The conversation is a manually merged v3 card, which lists no audio saved under itself | With the session's next save |
| `staged_missing` | The staged copy is gone | No: nothing is left to save from |
| `gone`, `sync_off`, `unsupported_protection` | The conversation was deleted, or the owner's current settings refuse a copy | No |

```sql
SELECT audio_state, count(*) FROM session_chunks WHERE audio_state NOT IN ('saved', 'no_words') GROUP BY 1;
```

## Worker database cost on PostgreSQL 16.16

[Statement measurements](testdata/workerd-pg16.txt) cover 320 SQL call sites or variants
in 570 cold/warm pairs. The file starts with an index and table key. Rows give an ID,
Go file and line, function, cold and warm measurements, warm output rows and executed
access paths in plan order. A plus line repeats the previous query for the largest owner.
The first line is an ordinary owner or a global query. Decimal IDs distinguish SQL variants.
IDs below 184 are in sessionstore, 184–240 in queue, 241–244 in workerd and 300+
in sessionprivacy for worker sweeps. Playbackworker uses document, object and Redis
operations and has no direct PostgreSQL statements.

* Each measurement gives execution microseconds / shared blocks hit or read / shared blocks read.
  Rows are plan-root output, so a write without RETURNING can have zero output.
* A bare key denotes an index, `*` a sequential scan and `!` an index processing at least
  100 entries and at least 20 times its output or the statement output. Counts include
  discarded rows and use PostgreSQL's rounded per-loop averages. Aggregate, existence
  and write plans can legitimately meet this threshold.
* Dots separate nodes. `^` marks an in-memory sort, `~` a disk sort, `#` a batched hash,
  `@` a function scan and `-` no such operation. A slash suffix counts temporary blocks
  written. A vertical bar separates differing cold and warm paths.
* The publication probes (10, 91, 346) wrote 620–628 temporary blocks hashing tenants.
  The ten-minute refresh slice (345) sorted 240,497 candidates on disk, writing 976
  blocks. In a separate repeat after load, deduplicating active chunk owners before
  the UNION returned 22,157 owners in both runs and reduced temporary writes from
  1,060 blocks to zero. This adapter is outside the changes here.
* Full sessions scans include the audio backlog (26–27), offline cohort (42) and
  retention sweep (139). Exact queue statistics (239) scan jobs. Many other sequential
  scans are empty auxiliary tables. The tenant cascade hides an internal scan behind
  the function call (231–232). A direct DELETE by uid confirmed 4,199,964 discarded
  jobs for a 36-job owner.

### Method and limits

A 32 GiB filesystem allowed a 7% fixture with space for WAL, indexes and test databases.
The initial load had 140,000 owners, 350,000 sessions and 4,200,000 each of chunks and
jobs. Every twentieth recording was pending. Three owners had 50,004 chunks each,
the ordinary probe had 36. Sessions had 12 chunks, 5% were native, and finished chunk
rows were about 1.8 KiB including 896 bytes of synthetic text. Job durations were 60
or 120 seconds when ready. VACUUM ANALYZE followed loading. The allowance and speech
comparisons also seeded real outstanding metadata and repeated vacuum and analysis.

The inventory used Go constant expansion and SQL and parameters from integration tests,
with fixture keys substituted. Measurements use EXPLAIN (ANALYZE, BUFFERS, TIMING OFF,
FORMAT JSON) in rolled-back transactions. The private cluster restarted before each
pair, with a best-effort OS cache eviction of database files. Cold means empty shared
buffers. Warm means an immediate repeat with 768 MiB shared buffers and 4 MiB work_mem.
These are individual samples. Some operations probe a missing or ineligible row.
Utility statements and migration DDL have no execution plans here. This covers observed
dynamic SQL shapes, not every argument combination or generic prepared plan.

The census started at 0b5e15575. Changed statements from 79598c564 and additional
sweep and ledger probes were measured after loading and indexing. The following
comparisons use separate matched runs on the populated cluster. The figures include
the work to mark 177 reservations and read 202 outstanding speech decisions.

| Probe | Cold ms before → after | Warm ms before → after | Warm blocks before → after | New index bytes |
| --- | ---: | ---: | ---: | ---: |
| Seeded retention sweep | 2553.53 → 39.12 | 235.95 → 35.81 | 131212 → 12446 | — |
| Erase 36 jobs | 521.34 → 44.78 | 393.38 → 0.71 | 274059 → 248 | 34930688 |
| Erase 50004 jobs | 2730.01 → 2399.64 | 502.70 → 101.66 | 493276 → 222837 | same |
| Free settlement | 2338.69 → 59.69 | 46.82 → 5.03 | 24231 → 4727 | 16384 |
| Cover page of 100 owners | 2852.79 → 120.51 | 333.70 → 4.14 | 123483 → 6651 | 2473984 |
| External claim, 30 s ceiling | 5591.85 → 0.40 | 759.32 → 0.085 | 783942 → 3 | 5955584 |
| Speech decisions | 2129.56 → 1.08 | 43.64 → 0.162 | 20131 → 72 | 73728 |

Sizes are pg_relation_size at build time. After the load tests, including moving
all scheduled jobs into the future and back, queue 007 and 008 occupied 35,102,720
and 21,372,928 bytes. Sessionstore 023–025 occupied 16,384, 5,226,496 and 163,840
bytes respectively. Allow for churn when sizing the builds.

### Concurrent run

On the merged code a 75-second run of queue.Start reached 64 simultaneous handlers
and drained 1,522 synthetic jobs without errors. Eight upload streams (80 ms) and eight
poll streams (40 ms) made 7,206 admissions and 14,300 status reads. The harness called
the store methods for publication, promotion, summary, retention, expiry, reopening,
route depth, age, custody and receipt polls. Loopback HTTP took 3 seconds per job and
65 ms per writer or summary call. This exercised real dispatch, guard and store code
with synthetic handlers. It did not start the entire daemon or contact vendors.
Race tests ran on a separate cluster on the same host.

| pg_stat_statements | Calls | Total seconds | Mean ms | Max ms |
| --- | ---: | ---: | ---: | ---: |
| Fair job selection | 1522 | 176.04 | 115.66 | 801 |
| Status | 14300 | 26.87 | 1.88 | 238 |
| Admission tenant lock | 7206 | 21.16 | 2.94 | 344 |
| Publication targets | 72 | 14.86 | 206.38 | 2898 |
| Admission session lookup | 7206 | 13.63 | 1.89 | 292 |
| Active custody pages | 82 | 13.31 | 162.34 | 2091 |
| Route depth | 2 | 11.58 | 5788.66 | 10029 |
| First age | 3 | 11.22 | 3738.81 | 8283 |

The fair turn index initially found work in 45 buffers. After many turns it visited
63,256 tenants for one claim, using 191,087 buffers. Precomputing due owners took
2351 ms cold versus 221 ms. The subsequent partial turn index and repeat run
are documented in the queue README. With all work in the future
the current claim used three buffers. The 75 empty promotion polls were cheap.
Eight empty retention sweeps averaged 154 ms under contention. Publication ran
each second and age sampling repeated related work every 30 seconds. Custody made
82 page queries in two passes. Receipt polling made 374 reads of one fixed handle
in this harness. Request rates here are synthetic. Fleet sampling and owed audio
are tracked separately in #30717 and #30725.

PostgreSQL logged 57 lock acquisitions after at least 50 ms on the admission
FOR NO KEY UPDATE (32 tuple, 25 transaction ID, maximum 314 ms), with no deadlocks.
Activity was sampled every 20 ms. During external initialization, flush and summary
HTTP calls, snapshots showed idle transactions holding locks. The corresponding
calls are in publication.go (Recover, Initialize, Flush) and summary.go (EnqueueSession).
The guard held session advisory locks across HTTP without an open transaction.
Tenant and subject scopes also hold session advisory locks across their callbacks.
Source inspection additionally found DiscardEmpty, retention seed and undo document
reads, and purge verification, hold checks and object removals inside transactions.
Moving those calls would change the ordering guarantees.

### Existing installations

Queue 007 and 008 and sessionstore 023–025 require deploy-approved and manual migration.
Run the CREATE INDEX CONCURRENTLY statements in their headers separately, outside any
transaction, using the owning role and the installation schema. Build one at a time
per table. Verify each definition and pg_index.indisvalid and indisready before
migrate-only records checksums. An interrupted build can leave an invalid index.
The migrations refuse to start a regular build on populated tables. New empty
installations create the indexes directly. No runtime grants or secrets change.
Queue 009 also requires a staged backfill. See the queue README.

### Network calls and database ownership

A second run paused each dependency for ten seconds on PostgreSQL 16. The
writer and summary tests wrapped the real store methods in a tenant scope.
The retention test inserted the delay at each document read with a local
Go test overlay and used the Firestore emulator for the read. Purge used
delayed callbacks. A separate query sampled pg_stat_activity and pg_locks
once per second in each isolated test database. These are counts of idle
transactions and of backends holding advisory locks, which can overlap.

| Call | Idle transactions | Advisory holders | What the guard orders |
| --- | ---: | ---: | --- |
| Initialize | 1 | 1 | The selected target, first attempt and recovery witness against deletion and a competing publication |
| Flush | 1 | 1 | The exact assembled revision and retention permission against settlement and a retention marker |
| Summary enqueue | 1 | 1 | The idle revision, late results and retention generation until the outbox accepts the request |
| First native retention read | 2 | 3 | Admission and the first recording marker, including the enclosing admission path |
| Legacy seed read | 1 | 2 | The missing marker against first admission, retention changes and erasure |
| Undo read | 1 | 2 | The blocked operation and matching postimage before reopening |
| Inferred purge verification | 1 | 0 | The queued notice and its inferred status. The stub replaces the verifier, which takes another tenant scope in workerd |
| Purge hold, object removal, refused staging, external part | 1 each | 1 each | The owner's exclusive gate against staging and the last-reference check against reuse |

The normal seeder hit its context deadline at this delay. The direct
SeedRecording probe completed. The delays measure connection ownership,
not configured production timeouts. Recovery and empty discard were
inspected in code only.

The session-wide queue.Tenant barrier supplies the live document capability.
Publication also takes the subject lock. Releasing either and accepting a
later SQL compare-and-set would leave the remote writer without a check of
the current SQL lease when it commits. A stale initialization, text write,
summary dispatch or object removal cannot be retracted by rejecting its SQL
acknowledgment. The same applies to provisional document cleanup. Even a
read-only seed or verification still needs the live tenant scope. Those sites
retain their guards. The separate withheld-text gate in sessionprivacy can
run outside SQL because only its conditional SQL completion removes the text.

### Four simulated hours of churn

PostgreSQL 16.16, 7% fixture after the worker run. Each of 24 ten-minute
batches replaced 12,000 finished jobs with new, timed jobs, leased them,
completed them and added 12,000 chunks. This represents 20 jobs per second
in batches. New audio ranged from 30 to 149 seconds. One chunk in ten
started on hold. All were completed with a speech decision and a free
reservation, then settled. This deliberately exercises the partial indexes
in bursts. The timestamp step was 50 ms and the recording number was
1 + (7919 × event number) mod 350000. The synthetic counter used a widened
product for the last two batches. Row deltas confirmed 288,000 inserts
and deletes in queue_jobs, 288,000 new chunks and 576,000 updates per table.

The tables were vacuumed and analyzed each simulated hour. Sizes below
are pg_relation_size in KiB. Clean sizes came from REINDEX INDEX CONCURRENTLY
on the same rows at the end. Excess is the share of the four-hour file
above that clean size. It includes reusable space. Density and deleted
pages are pgstatindex observations just before the final rebuild.

| Index | Start | 1 h | 2 h | 3 h | 4 h | Clean | Excess | Leaf density | Deleted pages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| queue_jobs_tenant | 34112 | 34248 | 34272 | 34296 | 34328 | 34688 | 0.0% | 93.0% | 0 |
| queue_jobs_audio_due | 5648 | 12408 | 19168 | 19216 | 19216 | 5648 | 70.6% | 89.64% | 1690 |
| session_unsettled_free | 16 | 864 | 3224 | 5752 | 6640 | 16 | 99.8% | 7.34% | 822 |
| session_cover_candidates | 2416 | 4792 | 4800 | 4800 | 4800 | 2416 | 49.7% | 45.48% | 0 |
| session_speech_due | 72 | 2792 | 9792 | 17056 | 19616 | 72 | 99.6% | 11.78% | 2395 |
| queue_tenants_scheduled | 984 | 3088 | 3352 | 3616 | 3856 | 984 | 74.5% | 46.17% | 241 |

The tenant job index was denser than the rebuilt copy, so its excess is
reported as zero. Cover pages split early and then stabilized. The largest
relative increases were in two small, transient sets, unsettled reservations
and speech decisions. Both occupied mostly deleted pages. Vacuum can make
these pages reusable without returning the bytes to the filesystem. Inspect
actual file growth alongside buffer counts before scheduling a rebuild.
The second warm probe after hour four used 51 buffers for a turn, 95 for
speech and 7,377 for cover. After the rebuild the counts were 50, 71 and 7,367.

No updates in the main job and chunk cycles were HOT. To isolate incremental
loss, two unlogged copies of the same 60,000 rows per table were tested,
retaining all original indexes in both and adding the five indexes to one
copy. Neither copy had HOT updates among 180,000 job transitions or 70,702
chunk metadata changes. Both had 2 HOT updates among 3,536 timestamp edits
and 961 among 3,649 speech-length edits. An artificial audio_seconds-only
update on 3,616 jobs lost 1,628 HOT updates (45.0% to zero) with the audio
index. Ordinary enqueue sets the length at insert. The control isolates
index dependencies and excludes triggers. On the full queue the turn hint
added 485,694 tenant updates during the simulation, none HOT. Batches
generally gave one job to each participating owner, so this stresses the
empty-to-active transition more than sustained backlogs.

With 4,200,000 jobs after churn, 182,200 were unfinished. No owner marked
inactive had an unfinished job. After the clean builds, another five paired
runs of the turn query took 208.327 → 4.434 ms cold and 94.328 → 0.247 ms
warm (medians). The original walk took 245,196 warm buffers, the filtered
walk 44.

A separate local race-test overlay started 64 workers and raced eight single
producers against eight transactional batch producers on identical keys.
Each pair submitted 200 jobs across 12 owners, half ordered. Both runs
completed all 1,600 distinct jobs with one attempt each and no worker errors.
