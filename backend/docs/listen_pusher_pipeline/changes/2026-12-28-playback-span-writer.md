# Publish a compact playback list only when growth was refused

The sync saver and repair transaction try [packed spans](../../../models/playback_spans.py)
after alias retention and only if the plain write would exceed the existing list or document limit.
Both checks apply again to the candidate. A refusal leaves the previous list intact and reports `too_large`.
Very fragmented recordings can still exceed the limit from the file maps and keys alone.

## Order and rollback

Before setting `PLAYBACK_SPAN_READER_VERSION=z1`, Release must verify the reader change is in the source
provenance of **every** serving digest. Check all positive Cloud Run traffic revisions, every ready pod's
imageID and the latest actual job pods, including separate image pins. Cover backend, backend-sync,
backend-listen, integration and desktop backends serving these routes, pusher, batch workers, go-playback-saver,
record-seal workers, record-seal-repair, record-projection-consume and Go apid, audiomerged and workerd.
Include any separate card, speaker, merge and maintenance workers that read the same documents.
Drain old replicas and jobs. Check rollback candidates the same way. A desired image, a build or zero
pods cannot prove that a reader serves. Keep packing off if any path is unknown.

Set `PLAYBACK_PACK_SPANS_ENABLED=false` or remove the version acknowledgement to stop publishing compact lists.
Keep dual readers for stored rows and card aliases. A pre-reader detail validator may reject compact spans.
The lookup keys, file boundaries, claims and deletion fields never change. Never downgrade readers below the
dual-reader release with compact rows outstanding.

## Repair

For an authorized recording with an absent or partial list, from the backend runtime run
`python -c 'import sys; from database.record_projection_rebuild import mark_due; mark_due(*sys.argv[1:])' "$OWNER" "$RECORDING"`
then let the enabled apply-mode `python scripts/record_projection_rebuild_job.py consume` job consume the marker.
A previously refused marker can already have been retired. Verify the disposition, full list readback and the
card wake before declaring recovery. Repair lists existing objects under privacy and revision checks and
requires no re-upload. There is no automatic historical scan.
