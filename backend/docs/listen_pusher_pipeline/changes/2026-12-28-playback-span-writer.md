# Publish a compact playback list only when growth was refused

The sync saver and repair transaction try [packed spans](../../../models/playback_spans.py)
after alias retention and only if the plain write would exceed the existing list or document limit.
The saver decodes each packed file and compares the full file and both binary64 endpoints before writing.
A mismatch stops the write, keeps repair debt and increments `omi_playback_span_roundtrip_failures_total`.
Both size checks apply again to the candidate. A refusal leaves the previous list intact and reports `too_large`.
Very fragmented recordings can still exceed the limit from the file maps and keys alone.

## Order and rollback

Before setting `PLAYBACK_SPAN_READER_VERSION=z1`, Release must verify the reader change is in the source
provenance of **every** serving digest. Check all positive Cloud Run traffic revisions, every ready pod's
imageID and the latest actual job pods, including separate image pins. Check parked workloads before resuming them too.

| Source | Images and entry points to check |
| --- | --- |
| `deploy/runtime_env/prod.overlay.yaml`, `deploy/ops/prod.yaml` | `backend`, `backend-sync`, `backend-sync-backfill` (separate traffic pin), `backend-integration`, `notifications-job` (daily summary deserializes conversations). Include tasks for Home, cards, merge, speakers, uploads and exports. |
| `charts/backend-listen`, `charts/pusher` | `backend-listen` including canary slots, `pusher` and separate image pins. |
| `charts/batch-pipeline-worker/templates` | `prod-omi-batch-pipeline-worker` including `-t4`, `-borrow`, `-cpu3`, `-pb`, `-preview` and any split `-spot` deployment. Check `go-playback-saver` Job and Deployment separately, `record-seal-worker`, `record-seal-repair` (including sharded runs), `record-seal-sweeper` and `record-projection-consume`. |
| `backend-go/cmd`, `backend-go/deploy` | `apid` (views, mutation responses, speaker and sync readers), `audiomerged` (artifact authority), `workerd` (coverage). Include replay binaries if pointed at stored documents. |
| Separate invocations | Verify the backend image used for DSAR and operator repairs, including `repair_record_orphans.py`, backfills and any independent speaker, summary or merge worker. Check `desktop-backend` if it serves shared conversation readers. |

The projection sweep and census examine markers and terminal state. Neither needs span times.
Go pushd uses file IDs for seal checks. The X connector, frame retention, day-three email and messaging
maintenance jobs have no span decoder in their current paths.
Drain old replicas and jobs. Check rollback candidates the same way. A desired image, a build or zero
pods cannot prove that a reader serves. Keep packing off if any path is unknown.

Set `PLAYBACK_PACK_SPANS_ENABLED=false` or remove the version acknowledgement to stop publishing compact lists.
Keep dual readers for stored rows and card aliases. A pre-reader detail validator may reject compact spans.
The lookup keys, file boundaries, claims and deletion fields never change. Never downgrade readers below the
dual-reader release with compact rows outstanding.

## Repair

Conversation responses and account exports expand packed spans. On a broken entry they keep the words
and the other files, omit the combined artifact and report `audio_status` as `sound unavailable`.
The alignment probe checks the public detail response and rejects storage strings. Workerd stops the
affected recording scan instead of assuming it found silence. The `omi-go-session-audio-damaged` ticket
counts failed scans, including retries. Stop packing and keep dual readers in place during investigation.

For an authorized recording with an absent, damaged or partial list, from the backend runtime run
`python -c 'import sys; from database.record_projection_rebuild import mark_due; mark_due(*sys.argv[1:])' "$OWNER" "$RECORDING"`
then let the enabled apply-mode `python scripts/record_projection_rebuild_job.py consume` job consume the marker.
A previously refused marker can already have been retired. Verify the disposition, full list readback and the
card wake before declaring recovery. Repair lists existing objects under privacy and revision checks and
requires no re-upload. There is no automatic historical scan.
