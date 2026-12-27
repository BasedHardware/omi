# gp-sync-http

Unit builds the 16 routes specified in [DESIGN.md](../../../docs/ports/synchttp/DESIGN.md); no binary mounts it.
ReceiptsWaitUnit builds `POST /v2/sync-local-files/receipts/wait` alone, gated per account by `receipt_long_poll`; `cmd/apid` registers it as `synchttp-receipts-wait` ([apid README](../../../cmd/apid/README.md#synchttp-receipts-wait)).
StatusPollUnit builds `GET /v2/sync-local-files/{job_id}` alone for Go Batch session handles (`bp_go_<64 hex>`): any other id is a misroute and gets the retrying 503 without a read; `cmd/apid` registers it as `synchttp-status-poll` ([apid README](../../../cmd/apid/README.md#synchttp-status-poll), including its cached deletion gate).

The upload lease uses the owner and original WAL content HMAC. Its committed
`job_id` can be the distinct `bp_go_` handle of the decoded manifest.
`syncreceipts.Admission` checks the complete owner-bound manifest. A staging-only
reply cannot acknowledge custody. Replays and exact-file PUT lookups reread session
status. A missing session keeps the phone responsible for the original audio.
TestReceiptAfterCollisionUpload in cmd/apid checks that a phone can use the original
collision suffix to recover the same job after a lost POST reply. Only receipt
lookups use the staged spelling. Signed retry claims keep their wire names.

The [Go upload integration test](testdata/wiring/session_test.go) uses a known silent
decoder output, real session admission in Postgres, the Firestore emulator and Redis.
Production POST still needs original-file archival, policy and custody checks, WAL
decode and the workerd handoff. Playback still needs the owner-fenced artifact
reader, signing and merge scheduling. Neither surface is selected in apid.

* TestFilename, TestMultipart, TestEmpty and TestBoundsAndOffsets cover the WAL parser and admission limits.
* TestRouteAuth exercises route construction and the shell. TestLivePollAndFence exercises the real Redis script and Firestore fence. TestReceiptWaitOutcomes covers the receipts/wait answer for each waiter outcome. TestReceiptsWaitUnitGatesPerAccount covers the focused unit, its flag check before the poll counter and its policy. TestStatusPollGuardReadsNothing and TestStatusPollAnswers cover the status poll unit: the guard, each answer and its reads.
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

UploadUnit binds just the multipart POST in apid as
[`synchttp-upload`](../../../cmd/apid/README.md#synchttp-upload).
It shares parsing and validation with Unit, then submits the original bytes
directly to the session intake. TestSyncUploadRecorded in cmd/apid checks
the response against the Python decoder and upload handle.

## Capture marker, manifest and receipt probe

The three standalone POST units in cmd/apid leave upload, playback and held
recordings on their existing paths. They have no audio write or delete port.
The marker updates an existing session, with a separate best-effort ledger
transaction. Manifest retries keep the first claim's six-hour Redis expiry.
The probe charges the coverage counter after validation and checks committed
frame tables before returning any ranges. Keep the units outside deployed
allowlists until separate route and grant review.

For a local replay from backend-go, run

    scripts/with-postgres.sh scripts/with-firestore.sh scripts/with-redis.sh go test -count=1 -v ./cmd/apid ./cmd/apidreplay -run '^TestCapture'

To check a Python recording, set u to capture-end, capture-manifest or
capture-receipts and run from backend-go with the backend virtualenv installed.

    d=$(mktemp -d)
    tar -xzf cmd/apidreplay/testdata/$u.tar.gz -C "$d"
    (cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --jobs 3 --unit synchttp-$u --dir "$d" --check)

To refresh after reviewing a Python change, omit --check, repeat with --check,
then repack the case files and their manifest with GNU tar.

    tar --sort=name --mtime=@0 --owner=0 --group=0 --mode=644 --numeric-owner -C "$d" -cf - $(ls "$d" | sort) | gzip -n >cmd/apidreplay/testdata/$u.tar.gz

The replay fails on any case exceeding Python's Firestore reads. Examples
are 5/5 (Go/Python) for a stored marker, 3/4 for a duplicate, 7/9 for a
manifest and 6/9 for paged receipts. These exclude cold flag cache loads.
The storage stub checks expected GETs, including pagination and generation.
The recordings exercise the private bucket and default capture clock policy.

Rollout needs the existing Firebase verification and activity grants, account
and conversation point reads, session and ledger updates for end, Redis,
matching stage, clock, lease and cohort settings, and the same signing and
encryption keys as Python. The probe also needs flag project reads and
private bucket list/get. No new composite index or SQL grant is needed.

## Playback URLs and precache

The separate `synchttp-audio-urls` and `synchttp-audio-precache` units both
require write selection. Even a GET can schedule a merge. Neither unit
streams or deletes audio. Keep file downloads, held audio and multipart
upload on their existing paths. No deployed allowlist selects these units.

Use the recording commands above with `u=audio-urls` or `u=audio-precache`.
For the two server mounts and the recorded requests, run

    scripts/with-postgres.sh scripts/with-firestore.sh scripts/with-redis.sh go test -count=1 -v ./cmd/apid ./cmd/apidreplay -run '^TestAudio'

The local providers check object paths and generation, signing input and
decoded task requests. The worker does not run. With warm flags, one file
costs 4 Firestore reads in Go and 6 in Python for either route. The history
lock costs 8 in both. Multiple aliases cost 25 and 29 respectively in the
precache fixture. Go checks the current owner for each alias and skips the
extra initial refresh. Redis reuses a signed URL with at least 900 seconds
left after checking the object. Compare TTL at request time.

Before selecting these units, configure the same history flags, reviewers,
regional bucket cohort, on-demand and recovery settings as Python. Use
`AUDIO_MERGE_DISPATCH_MODE=cloud_tasks` with the ordinary handler URL as
OIDC audience. Tagged staging probes use a different audience in Python.
URL polling accepts `PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED=true`. With this
setting, a batch_live_v1 or batch_sync_v1 owner without recording pieces or
audio files needs Python's metadata repair. Go returns a counted 503
(`playback_repair`) before dispatch in this case. Port the repair and its
timeout response before routing this traffic. Keep inline merges on Python.
Both playback GETs can enqueue work and are excluded from read-only replay.

Use existing Firebase, activity and Redis access plus Firestore reads for
flags, account, devices, conversations, deletion markers and cohorts.
Grant task creation on `AUDIO_MERGE_TASKS_QUEUE` in `SYNC_TASKS_PROJECT`
and `SYNC_TASKS_LOCATION`. The dispatcher needs permission to act as
`SYNC_TASKS_INVOKER_SA`, which must be able to invoke `AUDIO_MERGE_HANDLER_URL`.
Polling needs object reads in `BUCKET_PRIVATE_CLOUD_SYNC` and, when used,
`BUCKET_AUDIO_DERIVED`, plus signBlob on the runtime service account.
No new secret, SQL grant or composite index is required.

## Playback file download

The standalone `synchttp-audio-file` GET requires explicit write selection.
A cache miss can enqueue a named merge task. Storage access is read-only.
The same request can return an MP3, a legacy WAV, raw PCM, a separate
phone original, a recording redirect or a polling response. The route is
absent from deployed allowlists.

Use the recording commands above with `u=audio-file`. Run the full replay
with libopus headers, pkg-config and ffmpeg installed. The Python recorder
also needs a working native Opus decoder. Check it inside the same emulator
wrapper that launches the recorder. Without libopus, a valid original can
record as a 404. On macOS, set `DYLD_FALLBACK_LIBRARY_PATH` to the native
library directory inside that wrapper if necessary.

    ../backend/.venv/bin/python -c 'import opuslib; opuslib.Decoder(16000, 1)'

    scripts/with-postgres.sh scripts/with-firestore.sh scripts/with-redis.sh go test -tags libopus -count=1 -v ./cmd/apid ./cmd/apidreplay -run '^TestAudio(File|Routes)$'

The recorder stops at redirects and hashes successful binary bodies before
text conversion. Python can issue chunk GETs concurrently. The replay checks
each object's request budget and every distinct payload path, allowing Go
to reuse listed metadata and repeated timestamps. Firestore reads in Go
and Python respectively were 4 and 6 for a single file, 8 and 8 for a
history lock, 7 and 11 for a cached recording alias, 16 and 28 for a phone
original, and 20 and 38 for an original published on a derived card.

Use the URL polling configuration and grants above, including Cloud Tasks
dispatch. Build with `-tags libopus`, supply
`ENCRYPTION_SECRET`, and match Python's `OMI_ENV_STAGE` and archive settings.
Before traffic the image needs ffmpeg with a FLAC decoder. A requested
FLAC part without a decoder returns a counted 503 (`flac_unavailable`)
before any audio bytes, without changing stored audio. Grant reads for the stage intake,
privacy authority and published raw routes, plus object listing and reading
on the private and applicable derived and canonical regional buckets
(`BUCKET_AUDIO_CANONICAL_REGIONAL`). No additional composite index, database
migration, or object mutation grant is required.

Known-size renditions stream from one GET. Inline PCM uses a 64 KiB copy
buffer and an unlinked temporary file. Provide private disk-backed scratch
space for the decoded parts of each concurrent download. Memory also holds
the chunk index and a decoder packet or authenticated envelope at a time.
Silence and overlap trimming use reader offsets. The worker's 256 MiB and
10,000-object limits do not apply to inline PCM. Unknown-size renditions
retain the 256 MiB bound. Qualify those and regional archive layouts before
enabling the route. Held recordings retain their current handler.

## Sparse capture upload

`synchttp-capture-upload` owns reconstruction on POST
`/v2/capture-receipts/upload`. It checks access before and after reading
private packs. A verified original goes to the existing backend-sync
`/v2/sync-local-files` handler. Python retains job admission and custody.
Go has no storage write or deletion grant.

Run the capture checks above with `u=capture-upload` and `u=capture-intake`.
The second archive holds independent full-file controls. TestCaptureUpload
checks the submitted name and bytes, the ordered storage reads, the response,
the local store deltas and the control's downstream effects. The read budget
includes both hops. Examples in Go/Python order are 6/9 for a miss, 14/15
for a reconstructed file in standby, 16/16 with a cold platform write and
19/20 with legacy admission warming. The controls cover refusals, query
validation and a 202 retry for a completed job. Verify new job admission
against the intended intake before rollout.

Keep this unit off deployed allowlists. Route-scoped service needs the
receipt probe grants, Redis, Firebase and activity access, a direct
backend-sync origin, ffmpeg and unlinked temporary storage. Match
`OMI_FLAGS_FIRESTORE_PROJECT`, `AUDIO_CUSTODY_FRAMED_PERCENT`,
`BUCKET_PRIVATE_CLOUD_SYNC`, `ENCRYPTION_SECRET` and sync stage to Python.
No new index or SQL grant is required. Qualify private-bucket frame layouts
and the decoded PCM bound of 256 MiB before enabling.

Keep requests outside syncCandidate on Python at ingress. They include
unknown lengths, requests above 9 MiB, evidence and unsigned recording
sessions. The safety fallback forwards the original sparse body after
Go admission, including on scratch failure. That path repeats admission
and needs a separate read-budget check before traffic.
