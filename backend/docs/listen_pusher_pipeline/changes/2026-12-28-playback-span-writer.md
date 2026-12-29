# Publish a compact playback list only when growth was refused

The sync saver and repair transaction try [packed spans](../../../models/playback_spans.py)
after alias retention and only if the plain write would exceed the existing list or document limit.
The saver decodes each packed file and compares the full file and both binary64 endpoints before writing.
A mismatch stops the write, keeps repair debt and increments `omi_playback_span_roundtrip_failures_total`.
Both size checks apply again to the candidate. A refusal leaves the previous list intact and reports `too_large`.
Very fragmented recordings can still exceed the limit from the file maps and keys alone.
The quiet saver compares unpacked card playback before trying the same limits. Summary writes
measure the stored list when they have no authority to replace it.

On v3 cards, the size check first measures the normal encoded document. Above the document planning limit
it verifies and remeasures compact audio before considering transcript parts. Recording pieces stay plain.
The commit reuses the checked encoding. Rebuilds can keep existing compact lists with new packing off.
A shorter changed card may fit plain again. An unchanged card keeps its storage representation.

## Order and rollback

Release must record the merged PR number and verify both capabilities in each deployed image.
Use the merged PR and the image digest's build provenance, since branch commits may disappear on squash.

| Capability | PR (replace before rollout) | Required marker |
| --- | --- | --- |
| Lossless playback spans, including export readers | `#<packing-PR>` | `playback-spans-z1` |
| Isolated damage and trimmed playback | `#<damage-handling-PR>` | `playback-damage-v2` |

For each digest extract the deployed Python `models/playback_spans.py` or the actual Go executable.
Run both checks on that file. Both must pass.
The environment acknowledgement alone does not prove reader support.

```sh
check_playback_reader() {
    LC_ALL=C grep -aFq 'playback-spans-z1' "$1" &&
    LC_ALL=C grep -aFq 'playback-damage-v2' "$1"
}
check_playback_reader "$EXTRACTED_READER"
```

Check all positive Cloud Run traffic revisions, every ready pod's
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

Set `PLAYBACK_SPAN_READER_VERSION=z1` only on writers after the checks above. In Cloud Run include
backend-sync, its backfill pin and backend-integration (sync saves, projection and repair on open), plus
any backend revision running these handlers or v3 card builds. In `charts/batch-pipeline-worker/templates` include every
worker variant running projection (`deployment.yaml`), both forms of the saver (`audio-saver.yaml`) and
the **record-projection-consume** CronJob (`record-projection-rebuild.yaml`). Check each rendered env and
any ad hoc repair process separately. The consume job has its own env. The sweep and census do not pack.
The acknowledgement authorizes new packing only. Reading and repairing existing compact lists are unconditional.

Set `PLAYBACK_PACK_SPANS_ENABLED=false` or remove the acknowledgement to stop new packing. A repair can
still replace an already packed or damaged list with a verified compact list if plain growth is refused.
Keep dual readers for stored rows and aliases. Do not roll back to a pre-reader image.

## Repair

Responses and account exports expand packed spans. A broken entry leaves the words and healthy files
readable, drops the dependent combined artifact and reports `audio_status` as `sound unavailable`.
A card with healthy windows returns one trimmed `conversation_audio` artifact with its timeline.
Unavailable aliases have no URL. Webhooks and app payloads keep the healthy files.
The Python and Go release checks hold only overlapping pieces of the same capture for a later check.
This includes damaged deleted recordings. When neither keys nor duration establish the extent,
allow one minute past the recorded finish. Independent deletion and privacy checks still apply.

The `omi-go-session-audio-damaged` ticket counts decode failures across readers, including retries.
Stop new packing and check reader versions. For an authorized affected recording use the backend runtime
to run `python -c 'import sys; from database.record_projection_rebuild import mark_due; mark_due(*sys.argv[1:])' "$OWNER" "$RECORDING"`.
Verify that durable debt is enabled and the consume job actually runs, or run
`python scripts/record_projection_rebuild_job.py consume` in the authorized repair environment.
It processes a bounded page of due markers. A pre-fix consumer may already have removed the original marker.
A final size refusal retires the observed marker. Check the limits and saved pieces before requesting
another repair. The commit rechecks storage consent and erased audio. A trimmed recording is still repaired. A failed write retains debt.
A matching recording still owes a card wake, and a failed wake keeps the marker.
Verify the disposition, decoded list, wake and next release pass. There is no automatic historical scan.
