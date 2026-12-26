# gp-sync-http

The original Unit builds the family described in [DESIGN.md](../../../docs/ports/synchttp/DESIGN.md). The serving binary mounts the individual units below.
ReceiptsWaitUnit builds `POST /v2/sync-local-files/receipts/wait` alone, gated per account by `receipt_long_poll`; `cmd/apid` registers it as `synchttp-receipts-wait` ([apid README](../../../cmd/apid/README.md#synchttp-receipts-wait)).
StatusPollUnit builds `GET /v2/sync-local-files/{job_id}` for PostgreSQL sessions, materialized views, Batch intakes and legacy jobs. `cmd/apid` registers it as `synchttp-status-poll` ([apid README](../../../cmd/apid/README.md#synchttp-status-poll), including its cached deletion gate).

The upload lease uses the owner and original WAL content HMAC. Its committed
`job_id` can be the distinct `bp_go_` handle of the decoded manifest.
`syncreceipts.Admission` checks the complete owner-bound manifest. A staging-only
reply cannot acknowledge custody. Replays and exact-file PUT lookups reread session
status. A missing session keeps the phone responsible for the original audio.

The [Go upload integration test](testdata/wiring/session_test.go) uses a known silent
decoder output, real session admission in Postgres, the Firestore emulator and Redis.
For the selected UploadUnit, apid wires encrypted archival, WAL decode and
direct Postgres admission. See the decision table below for requests that
still require Python. This unit does not provide playback.

* TestFilename, TestMultipart, TestEmpty and TestBoundsAndOffsets cover the WAL parser and admission limits.
* TestRouteAuth exercises route construction and the shell. TestLivePollAndFence exercises the real Redis script and Firestore fence. TestReceiptWaitOutcomes covers the receipts/wait answer for each waiter outcome. TestReceiptsWaitUnitGatesPerAccount covers the focused unit, its flag check before the poll counter and its policy. TestStatusPollValidation and TestStatusPollAnswers cover the status poll unit: the guard, each answer and its reads.
* TestCustody (through the real Redis receipt waiter), TestConcurrentAdmission, TestCaptureAndPlayback and TestCaptureEnd in the wiring fixture exercise both packages together against the emulators.

## Upload 503s on released phones

Every 503 on the two upload POSTs passes through `settle` (`Route.Refused`), whether a
handler, the shell or a failed backend-sync hop produced it. It applies the rule of
`backend/utils/sync/upload_retry_mark.py` (SCA-10562): a recording wait gets
`X-Omi-Record-Retry`, and an affected build's file of 71 hours or older gets the
daily-retry form. A backend-sync 503 passes through, because Python has already settled it.

* Python has always parsed the form before it refuses. Go refuses some uploads unread, so for an affected build it reads the part headers first and stops at the first old file. After a failed streamed hop, a stalled body or the end of the shutdown grace the names are unknown, which counts as old.
* A recording wait here has no `Retry-After`; none is added.
* The PUT probe answers 204 for an old file instead of a 503. A receipt lookup keeps its answer.
* `omi_sync_upload_retry_mark_total{method,outcome,client,reason}` has Python's labels. `reason` is the original code, or the shell's reason.
* There is no Go switch. Rollback is the `sync-upload` route share.

TestUploadRefusalMatchesPython replays Python's recorded answers. TestShellUploadRefusals,
TestBusyUploadRefusal, TestUnreadableUploadCountsAsOld and TestStalledUploadIsStillAnswered cover the unread bodies. When the
Python rule changes, rerun, from a backend/ that has it,
`OMI_ENV_STAGE=local PROVIDER_MODE=offline PYTHONPATH=. ENCRYPTION_SECRET=omi_test_secret_0123456789abcdef0123 SYNC_CONTENT_ID_SECRET=synthetic-test-key .venv/bin/python ../backend-go/internal/api/synchttp/testdata/record_retry_mark.py "<source>"`.

Run from backend-go. Include the composition fixture explicitly because Go wildcards omit testdata.

    TEST_FIRESTORE_REQUIRED=1 TEST_REDIS_REQUIRED=1 ./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/api/synchttp ./internal/adapters/syncstore ./internal/adapters/syncreceipts ./internal/api/synchttp/testdata/wiring

UploadUnit binds v1 retirement, the multipart POST and the PUT probe in apid as
[`synchttp-upload`](../../../cmd/apid/README.md#synchttp-upload).
It shares parsing and validation with Unit, then submits the original bytes
directly to the session intake. TestSyncUploadRecorded in cmd/apid checks
the response against the Python decoder and upload handle.

## Capture end

The full-mode unit `synchttp-capture-end` serves POST /v2/sync-capture-end.
The session transaction precedes best-effort measurement on an existing
pipeline ledger row. A resend may lower the pending count without changing
the original mapped end. Both transactions independently check deletion.
The Python defaults for SYNC_UPLOAD_WATERMARK_ENABLED and PIPELINE_LEDGER
are on. No audio object is involved.

From backend, regenerate the cases with
`../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit synchttp-capture-end --dir ../backend-go/cmd/apidreplay/testdata/capture-end`.
From backend-go, replay responses and changed state with
`scripts/with-firestore.sh scripts/with-redis.sh go test ./cmd/apidreplay -run TestCaptureEnd`.

## Manifest issuance and held listing

Use route mode with Redis for the three capture POSTs so the admission hook
records platform and device activity. The manifest unit uses SYNC_CONTENT_ID_SECRET
with ENCRYPTION_SECRET as fallback. The signature covers compact ASCII JSON,
including the owner. Use a dedicated local Redis for replay. The signed cases
retain their synthetic owner and require its keys to be absent before each case.
A retry invitation reads the short reservation memo only after a successful
six-hour claim. The record token cohort performs a second conversation read
without a session token to renew.

Use the capture-end recording command above with these unit and directory pairs.

| Unit | Directory under cmd/apidreplay/testdata | Replay |
| --- | --- | --- |
| synchttp-audio-file | audio-file | TestAudioFile |
| synchttp-audio-precache | audio-precache | TestAudioPrecache |
| synchttp-audio-urls | audio-urls | TestAudioURLs |
| synchttp-capture-manifest | capture-manifest | TestCaptureManifest |
| synchttp-held-audio | held-audio | TestHeldAudio |
| synchttp-held-audio | held-opus | TestHeldAudioOpus with `-tags libopus` |
| synchttp-held-commit | held-commit | TestHeldCommit |
| synchttp-held-manifest | held-manifest | TestHeldManifest |
| synchttp-capture-receipts | capture-receipts | TestCaptureReceipts |
| synchttp-capture-upload | capture-upload | TestCaptureUpload |
| synchttp-capture-intake | capture-intake | TestCaptureUpload downstream control |

The held fixtures select the dev namespace on the loopback emulator. They cover
cursor order, filtered index hits, the shared limiter and its outage behavior.
The download replay checks generation preconditions, encrypted object reads and
the complete WAV response. Build apid with libopus before
selecting this unit. Configure OMI_ENV_STAGE, ENCRYPTION_SECRET and read grants
for BUCKET_BATCH_PIPELINE and any retained source buckets. Keep the existing
`batch_pipeline_<stage>_jobs` composite index on state, owner_key, capture_at
ascending and segment_id ascending. Dev journal reads, stereo Opus and
missing packet recovery still need qualification before rollout. The combined
registry budget is 30,000 series.

## Shared receipt probe

The receipt query spends one UID counter after request validation. The handler
owns this charge because the reply and outage behavior belong to the inline
Python dependency. When apix supports declaring inline UID counters directly,
use that declaration and retire the corresponding InlineCoverage delegation.
TestCaptureRoutes checks a single charge across the whole serving stack.

The recorder uses a loopback Storage JSON API and synthetic pack contents.
Keep the framed cohort and mobile flag snapshot aligned with Python. Production
needs OMI_FLAGS_FIRESTORE_PROJECT, ENCRYPTION_SECRET and list/get access on
BUCKET_PRIVATE_CLOUD_SYNC. Firestore emulator mode disables cloud access.

## Sparse upload

Select only in route mode with the production sync intake and the probe
dependencies above. The reconstruction path additionally needs ffmpeg for
FLAC. Unsupported request shapes and scratch failures stream to Python's
sparse URL. Capture evidence and unsigned recording sessions also stay on
that path because Python checks the original path in WAL rollover. A
verified file goes to Python's shared sync-local-files handler
at the same fixed origin, with the original query and request headers.
Keep both Python registrations during this stage. No Go job is created here.

The replay checks storage order and the exact filename and SHA256 handed to
intake. It combines local effects with the separately recorded Python
full-file control in ledger standby. The test covers refusal after a hit.
It does not certify downstream job creation. TestCaptureForward verifies
the wire handoff against a local transport.

## Capture rollout boundaries

TestCaptureCombinedSelection in cmd/apid starts eleven units together in
route mode against the emulators. TestCombinedHTTP also mounts the two
streaming routes in full emulator mode with no upstream proxy. In that mode
the server cannot complete requests that require Python handoff.

Run the recorded cases from backend-go with
`scripts/with-firestore.sh scripts/with-redis.sh go test -tags libopus ./cmd/apidreplay -run 'Test(Capture|Held|Device|ChunkDiagnostics|Audio)'`.
The Python recorder uses the repository's Redis fixture. Go replay checks
actual Redis values and expiry, the Firestore document diff and ordered
requests to loopback Storage. TestCaptureRoutes also uses a local Firebase
signing key because apid's route policy requires Firebase for end and manifest.

The Python audio-merge-jobs/run handler remains the queue recipient.
Inline playback, retained originals and raw PCM require Python.

No unit selection here changes the serving allowlist. Before selecting
manifest issuance, check clock tolerances against the Python defaults and
plan for the Python process-local product metrics. Capture end and manifest
use the Firebase-only policy in backend/route_policy_manifest.yaml.

## Playback history

All three playback routes use the same free-history-30d rule, account notice
and client version checks as conversation detail. Configure OMI_FLAGS_FIRESTORE_PROJECT
and MARKETPLACE_APP_REVIEWERS as in Python. A qualifying old conversation
adds one account read and, for non-app readers, a scan of up to 200 devices.
The audio-urls history case records Python's 402, lock reason and activity writes.

## Playback queue

Precache runs only with AUDIO_MERGE_DISPATCH_MODE=cloud_tasks. Configure
SYNC_TASKS_PROJECT, SYNC_TASKS_LOCATION, SYNC_TASKS_INVOKER_SA,
AUDIO_MERGE_TASKS_QUEUE and AUDIO_MERGE_HANDLER_URL with the Python audio
worker as recipient. Allow task creation and service account use. Set
PLAYBACK_ON_DEMAND_ENABLED consistently. The queue replay compares the task
name, body, OIDC recipient and deadline in order, including a partial alias
failure. No inline caching, staging tag audience override or Firebase-only
pairing date lookup is provided. Test untrusted captures and offloaded
transcripts before selecting this unit.

## Playback polling

This GET needs write selection because it can create named tasks. It also
needs Redis, private object reads, attached service account metadata and IAM
signBlob. The control uses the actual Python Storage signer with a local
signing identity and compares the bytes to sign, URL, Redis TTL and tasks.
Match PLAYBACK_MANIFEST_RECOVERY_ENABLED and the regional cache bucket and
percentage. With AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED=true, set
AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT and BUCKET_AUDIO_DERIVED. Owners outside
the percentage get one cohort lookup per nonempty poll or artifact download.
Python can reuse a cached decision. The replay covers percentage selection,
individual cohort membership and default storage separately.
PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED must be false. The open-time metadata
repair worker is still in Python. Keep that traffic on Python until the same
repair is available. The artifact worker and its scheduling stay there too.

## Playback downloads

Use the polling prerequisites in production route mode. The fixed sync
origin remains responsible for retained originals, raw PCM and objects
larger than 32 MiB. StreamUpload provides the existing authenticated handoff
for these GETs, including query parameters and Range. It also imposes a
three-request concurrency bound per process. TestAudioSourceForward sends
the two raw source requests through a local transport. Keep the Python file
route available. The direct replay checks MP3 and WAV bytes, Range, aliases,
redirects, failure markers and dispatch. The recorder stops at the redirect.

## Held transcript settlement

The commit route shares the manifest counter and uses the current dev or
prod batch namespace. Grant Firestore writes on conversations, episode
links, jobs, allowance holds and privacy tokens. Configure Redis and
ENCRYPTION_SECRET. The replay checks encrypted fields after decoding them,
including the binding between the Home evidence and the source revision.

A new conversation uses the deterministic session ID and commits before
job settlement. Rejoining instead checks the source revision inside the
job transaction. An acknowledged retry requires every unit on the current
completed target. The Python delete cases differ. A missing target can
release its holds with a 404, while the privacy fence on a soft-deleted
target can abort the retirement with a 500.

## Firestore request cost

Add `-v -count=1` to the replay command to see the Go accounting interceptor
and Python recorder totals. These examples include the test shell and exclude
fixture setup. They count document reads per request, including empty lookups.
They do not estimate traffic mix, storage transfer, task execution or retries.

| Route and case | Go | Python |
| --- | ---: | ---: |
| Capture manifest, one | 7 | 9 |
| Capture end, stored | 5 | 5 |
| Receipt probe, one | 8 | 9 |
| Sparse reconstruction, one | 15 | 15 |
| Precache, one | 4 | 6 |
| Playback URLs, one | 4 | 6 |
| Playback URLs, v3 | 11 | 13 |
| Download, one | 4 | 6 |
| Held manifest, one | 3 | 3 |
| Held WAV, one | 13 | 12 |
| Held WAV, retained Opus | 18 | 17 |
| Held commit, create | 13 | 15 |
| Held commit, rejoin | 14 | 14 |
| Held commit, acknowledged retry | 5 | 5 |
| Device upload, one | 3 | 3 |
| Device ticket, one | 0 | 0 |
| Chunk upload, one | 3 | 5 |

The sparse Go measurement ends at the loopback handoff. A real dense
request adds its own admission and intake reads. The Python column measures
the original sparse request in standby. The standalone held create includes
a fresh account read and transactional checks before the create and before
settlement. Held WAV checks access again after fetching the source.

## Status poll routing

The direct session path still reads Postgres. For other handles the apid
poll reader checks stage-specific Redis jobs and admitted archival handles,
the owner-scoped Go ledger view, or a fenced Batch intake snapshot. The
adapter honors bpp_status_skip in FIRESTORE_READ_LEVERS, including the
per-account percentage and invalid-value rules. This applies to the PUT
probe as well. Result-bearing
reads check generation, tombstones and redirects. Ordinary WAL receipts
are distinct from separately saved originals.

Keep the existing production selector until write-capable polling is available.
The read-only unit returns the retrying 503 for stale lease recovery, terminal
claim or owned backfill-slot cleanup, pending merge redrive, coalesced targets
that need completion checkpointing. Keep those paths on Python. A stale
job with a live run lease can still be polled. Both GET and PUT check a
saved original against its signed receipt, pinned object and a second
authority snapshot. PUT also checkpoints completed groups after rereading
the member and group under the write fence. It persists the member expiry
and receipt together. The reader checks settled duplicate witnesses and
the release heartbeat.

The 274 GET comparisons comprise 266 store cases, a cold Python Batch
admission and seven sessions. Each session starts with the Go status from
a real Postgres upload. Python receives that value at its worker boundary.
The mounted GET must match Python's response and Redis charge. The worker
includes speech_seconds on terminal jobs. Python's response model drops it.

The 13 deadline cases include a zero budget (disabled), invalid settings,
auth expiry on each family of handles and a delayed limiter on WAL and
Batch. The apid shell starts its default route timeout before authentication.
The handler uses that deadline to account for elapsed time. It can return
the 503 with Retry-After 1 before charging Redis, but cannot interrupt
authentication in flight. Revisit this calculation if the shell timeout
changes or a shorter parent deadline is introduced. A bounded Batch read
that runs out of time returns processing with poll_after_ms 3000.

The frame cases use the same OMI_RELIABILITY_EXPERIMENTS override as
Python. Completed jobs with recorded capture evidence project intervals
after the transaction. A malformed claim omits the field. Ambiguous coverage
returns an empty list. The tests also compare materialized views with the
experiment on and off. For per-account evaluation, mount with a flag-store
consumer such as receipts/wait and configure OMI_FLAGS_FIRESTORE_PROJECT.
The existing apid bootstrap does not open the flag store for status alone.
Standalone deployments need that wiring before serving flagged accounts.

TestStatusPollStores in cmd/apid replays testdata/statuspoll/stores.json.
The recorder checks for zero document changes on GET, captures changed
documents on PUT and records the Redis poll count. The replay checks seeded documents, legacy job bytes, counter,
response types, status and headers. The recorder uses the dev namespace on
loopback because Python's FirestoreStore rejects the local namespace.

## Phone upload decision table

This describes the explicit routes selection of synchttp-upload. The left
column refers to backend/routers/sync.py at 87b54b07a. **Forward** means
send the original method, raw query, multipart bytes and application headers
to backend-sync with the existing proxy. Python owns the entire decision,
including Firestore, Postgres, Tasks, archive and cleanup. The shell either
streams the body directly or rewinds the scratch file. There is no second
submission to Python after Go begins staging.

| Python branch | Explicit route action |
|---|---|
| 798–806 v1 | 410 with Deprecation and successor Link. |
| 825–901 authentication, deletion gate, shared receipt, BYOK, phone-first, repair and optional protocol headers | Shell auth and deletion gate. Forward special protocols, repeated query keys and unknown Omi headers. Only ordinary timing, target, passive telemetry, phone-first=0, firmware, device model, control or treatment silence arm, resolved places, fresh journal and recovered=0 are candidates. |
| Multipart parser, missing files, malformed parts, file or field count and 200 MiB per-part limit | Forward chunked, encoded, unknown length, over 64 MiB aggregate and parser failures. Python enforces the 1,000-file and 1,000-field limits on those bodies. |
| 902–932 canonical names, empty and torn files | Drop parts of at most four bytes and move trailing collision sequence before timestamp unless names would collide. All empty returns 200 with two empty lists. Forward repair including its empty 409. |
| 933–965 journal recovery, future or early clock source, preflight tombstone or privacy refusal | Forward recovery and clock runs, early and invalid clocks. Python decides whether to clear the target, return 200 or refuse. |
| 966–979 cached coverage wait and session normalization | Forward session query and any active target memo. A missing, deleted or record-owned target goes to Python too. |
| 980–1003 standby and pre-connection gate | Forward standby for 503 and Retry-After 60. Go checks authority under the privacy and owner barriers. |
| 1004–1048 device, location, manifest proof, fresh lane selection | Forward signed evidence, manifest, End and recovery protocols. Unsigned ordinary uploads use backfill with the device hint. A resolved place with a Google place ID and bounded app payload can go straight into session metadata. Forward coordinate enrichment, coercion, invalid and larger location headers. |
| 1049–1084 fresh fair-use downgrade, daily ceiling, End conflict | Forward fresh admission, including its 429 and 409 responses. |
| 1085–1141 backfill bounds, pause, lookback, fresh throttle | Forward on validation failure or pause. Python returns its 413, 422 or 503 with Retry-After 3600 and backfill_capacity. The native bounds include 20 files, 64 MiB decoded, 3,600 seconds and 360,000 frames. |
| 1144–1209 allowance failure, kept on device, exhausted or locked | Forward phone-first and accounts outside the session grant policy. Python issues 503/60, 202, or 429/86400. Session intake reserves actual seconds for enrolled accounts. |
| 1214–1234 daily backfill cap | Forward when daily accounting is required. Python computes the wait to UTC midnight. |
| 1237–1312 source, BYOK, session conflict, lease, filename, duplicate, offsets | Forward BYOK, session, lease and bad input. Parse numeric offsets, canonical names and timestamps before admission. |
| 1313–1383 retained, future, estimated, early, device clock identity and reclassification | Forward special clock paths for Python's reclassification or retain-and-retry response. |
| 1395–1415 start/end trimming and single endpoints | Apply the existing offset adjustment. Session capture timestamps come from WALs. |
| 1417–1466 manifest binding, coverage recovery, exact repair and content identity | Forward manifest, recovery and repair. Go computes the same keyed identity over nonempty canonical file claims. |
| 1468–1513 pin, cancellation, archive and erase helpers | Forward Python pins, prior Python ledger entries and unestablished owners. Go checks the ramp, pin, generation and target before staging. |
| 1514–1611 coverage wait, ticket, record ramp and record End | Forward special coverage protocols, End and live recording ownership. Plain coverage advertisement alone permits an ordinary upload. |
| 1612–1663 record owner refresh, WAL eligibility, snapshot refusal, moved original and forced Batch | Forward recording traffic. Recheck ordinary target and owner inside session admission. |
| 1664–1739 prior ledger replay, rollover exclusions, record acceptance and refusal | Forward prior Python ledger, rollover and record branches. A committed Go receipt uses the replay rules below under the same locks. |
| 1740–1806 coverage handles, checkpoints, archival, forced Batch, candidate or legacy | Forward waits, archive-dependent paths, new enrollment, legacy and Python Batch. No Go Cloud Task is created for a forwarded request. |
| 1807–1929 Batch intake, evidence, cancellation, checkpoint, coverage annotations | For established Go owners, stage encrypted original, verify its generation and bytes, stamp platform, resolved place and V3 on new chunks, admit decoded chunks and commit SQL receipt before 202. Forward other owners before staging. |
| 1930–1968 no Batch response, finalization pending, future, unavailable and legacy dark fence | Python owns its fallback and retry headers. After Go takes custody, storage or authority failure returns retain-and-retry, never a fallback upload. |
| 1969–2002 errors, release and cleanup | Forward preflight failures. Native intake handles fenced refusals, retry marks and generation-specific cleanup. Shell closes unlinked scratch on return. |

The recorded v2 POST set has 49 native answers and 60 handoffs across
TestUploadPythonParity and TestUploadPythonLimits. Fourteen of those
handoffs also have an independent comparison of the local validator
outside explicit route selection. The remaining cases verify forwarding
as described below. PUT has 104 answers, including coverage precedence,
signed waits, owner transitions, repeated claims, originals, group
checkpoints and throttling. GET applies Python response validation to
Batch counts. PUT sends a stored total_files value directly. Five v1
fixtures cover authentication, deletion and the retired response with and
without files or query parameters.

| v2 POST result | Native | Forwarded |
|---|---:|---:|
| 200 empty | 3 | 0 |
| 202 | 43 | 33 |
| 400 | 1 | 7 |
| 401 | 1 | 0 |
| 403 | 1 | 0 |
| 409 | 0 | 5 |
| 413 | 0 | 5 |
| 422 | 0 | 4 |
| 429 | 0 | 1 |
| 503 | 0 | 5 |

TestUploadPythonParity uses the port_goldens app and compares the Python
response, Redis count and seeded documents. It records Python's outbound worker payload at a loopback
admission boundary with a synthetic acknowledgement. The Go side checks
committed Postgres rows, handle, content id, chunk keys, metadata, decrypted
WAL and staged speech WAV digests using a disk-backed GCS test endpoint.
Run with -tags libopus. For delegated errors it separately exercises the
local validator. All handoff cases check request preservation, absence
of Go custody and passage of the recorded Python reply through the proxy.
The upstream transport replays the response without repeating Python
writes. If the device is identified, the Go shell first records the same
user and device activity as Python. The mobile handoff cases check both
documents and the write count. Long-running worker processing, special
protocols and live storage permissions are outside this comparison.

In python-cold-staged the upstream runs with LocalStorageClient, Firestore
and Redis. The recorder decrypts the stored original and verifies a staged
object, repeats the POST and checks both poll and probe against the first
handle. Those requests leave the six changed documents intact. Go GET and
PUT then replay against that exact admission. The missing staging bucket
case returns Python's 503. Go takes no custody in either case.

### Replays, limits and read costs

Seven v2 POST cases also record a second request. On the ordinary path
a cache hit returns the queued admission again after publication, silent
completion or an allowance hold. In joined, POST returns a three-second
wait and GET returns the five-minute allowance hint. An untargeted upload
with GO_BATCH_SESSION_RECEIPT_LOOKUP=on uses the current projection.
PUT always asks for current status.

Failed and partially failed sessions still pass through the existing
missing-object retry decision. Published repairs marked phone_retry retain
the terminal projection required by TestIncidentReplay. Python
go_session_intake.py:793 can return queued in these cases.

The five TestUploadPythonLimits cases cover 1,000 and 1,001 empty files,
64 MiB plus one byte, 200 MiB and 200 MiB plus one byte. The last four
compare the forwarded request digest and use the Python response as the
upstream reply. TestUploadPythonParity also covers missing and deleted
targets, an explicit session, repair id, repeated timing keys, an unknown
Omi header, and prior Python receipts under both rollout settings.

For prior Python Batch owners, Go did three Firestore reads and zero
writes before forwarding each of the following timed uploads. Add these
three reads to Python's cost. The duplicate takes the original job id.
All 202 replies here came from the recorded upstream.

| Python fixture | Upstream response | Python reads |
|---|---|---:|
| Warming, rollout at zero | 409 dependency_warming | 8 |
| Queued | 202 queued, poll in 3 s | 15 |
| Active | 202 processing, poll in 3 s | 15 |
| Allowance held | 202 queued, poll in 300 s | 15 |
| Completed | 202 completed | 17 |
| Owner cancelled | 202 failed, owner_cancelled | 5 |
| Missing intake | 409 sync_content_in_progress | 12 |

Read counts below are for the synthetic owner and no activity hints.
record.py logs Python Firestore meter counts up to the worker boundary.
TestUploadPythonParity logs Go docstore reads including the intake fences.
These count different boundaries. Neither includes asynchronous worker
processing, Postgres queries, Redis traffic or object storage.

| Fixture | Python reads | Go reads |
|---|---:|---:|
| pcm | 9 | 15 |
| target | 11 | 21 |
| retry or joined (two POSTs) | 18 | 15 + 7 |
| retry-target (two POSTs) | 22 | 21 + 11 |
| lookup-found | 5 | 6 |
| lookup-absent | 2 | 10 |
| mobile-combined | 14 | 25 |
| python-mobile-prior | 18 | 7 before forwarding |

Replaying target uses 11 Go reads. The cold counts for native admissions
include V3 eligibility. In the table, only the two mobile examples write
activity, two documents each. Ordinary Batch polling reads a fence, the
intake, the ledger and
one job per segment, plus a witness for digest handles and authority reads
for result-bearing jobs. Session polls use SQL and the existing cached
deletion check. Legacy jobs normally use Redis. Keep the current grants
and environment in the apid README, including generation-specific object
access and session admission. Check the single-field job_id index on
sync_content_ledger and the existing held manifest query indexes. No new
traffic selection is included.

The registered GETs use the existing read-only activity hook. To match
Python's platform and device writes, serving needs APID_READONLY_ACTIVITY=on
in routes or read-only mode. The targeted session poll uses the production
route predicate and writer with iOS headers. It compares both documents
after normalizing the UTC activity timestamps.

### Scope of the comparison

For a lookup without a Firestore ledger row, Python's
utils/sync/wal_receipt_lookup.py (32–40) returns 204. The selected Go route
also checks the Postgres receipt for an established external Go owner
(cmd/apid/syncupload.go, 448–453). This retains the Go custody contract.
A missing receipt still asks the client to upload.

The same sync_local_files_v2 function serves capture-receipts/upload
(sync.py:818). Removing the sync-local-files decorator after cutover
would still leave that entry point using the Python implementation.
The other lane owns it. The release-hold route has no observed requests
in the supplied window. The desktop and web bindings are generated and
a search of app, desktop, web, sdks and plugins found no callers. It is
a deletion candidate. The v1 stub remains for the explicit 410 contract.
DELETE stays on Python pending writable DELETE selection, custom
counter mapping and the cancellation workflow.

## Held recordings

The manifest, WAV and commit have separate units. Keep both new units
out of traffic until the remaining formats and writes have been reviewed.
Download checks the held job, account, generation and source conversations
before and after fetching the pinned object. An OMIRECORD1 manifest adds
another check after rendering the retained sources. Each authority check
reads the deletion fence, owner, privacy record and relevant source records.
Use ENCRYPTION_SECRET, generation-specific object access and libopus.
The fixtures cover sealed WAV, PCM, WAL and stored Opus chunks, trimming,
resampling and encrypted sources. Keep journal generations, live FLAC,
stereo Opus, frame tables for gapped packs and digest overrides on Python.

Commit prepares the conversation under a write fence. A new conversation
can exist before settlement, even if a changed generation causes a 500,
as in Python. Repeating the request rejoins the deterministic conversation.
The next transaction checks the jobs and target revision again before
saving the transcript, job receipts, allowance and Home changes. The tests
compare normalized transcript IDs, decoded protected content, Firestore
mutations and Redis state. The body limit is 8 MiB. Offloaded transcripts
and indexed voice links need the corresponding transactional adapters.
The tests exclude best-effort search indexing and cache timing.

Run the recorders serially from backend-go with the local Python environment
and the emulator toolchain. Build with libopus to replay Opus. The verbose
upload test emits the seven session-wire JSON values used by --polls.

```sh
for recorder in statuspoll/record_stores.py syncupload/record.py syncupload/record_privacy.py; do
  ./scripts/with-firestore.sh ./scripts/with-redis.sh env PYTHONPATH=. ../backend/.venv/bin/python "cmd/apid/testdata/$recorder" || exit 1
done
./scripts/with-firestore.sh ./scripts/with-redis.sh env PYTHONPATH=. ../backend/.venv/bin/python cmd/apid/testdata/statuspoll/record_stores.py --commits
./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -tags libopus -v -count=1 ./cmd/apid -run '^TestUploadPythonParity$/(^pcm$|^joined$|^split$|^external-processing$|^retry-target$|^silence$|^target$)' >/tmp/sync-session.log
./scripts/with-firestore.sh ./scripts/with-redis.sh env PYTHONPATH=. ../backend/.venv/bin/python cmd/apid/testdata/syncupload/record.py --polls /tmp/sync-session.log
./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -tags libopus -count=1 ./internal/api/synchttp ./cmd/apid
```

## Parked recording privacy check

This route is mounted **only in the parity test**. To register it, extend
departures in internal/platform/apix/apitest/manifest.go with the same UID
to custom-counter mapping as GET status. The Python limiter runs in the
handler after validation and has a different 429 from the shell limiter.
Then move syncupload_privacy_test.go into the build, add full((*batch).syncPrivacy)
to selection and regenerate the inventory. The unit needs activity hooks, Redis
and Firestore. Its POST validates
both recording keys and the optional strict boolean before charging the
shared poll budget. A single fenced read checks the completed session,
account authority, tombstones and recording. A sibling needs a matching
origin, device and source plus its own completed binding. The ordinary
allow path costs six point reads inside the transaction, a sibling nine,
including the deletion fence. No composite index or audio access is needed.

TestSyncPrivacy runs the 53 answers from testdata/syncupload/record_privacy.py
through the selected route. The fixture supplies a synthetic authenticated user.
The tests compare wire answers, counter and documents. They do not exercise
production activity sinks or provider credentials.
