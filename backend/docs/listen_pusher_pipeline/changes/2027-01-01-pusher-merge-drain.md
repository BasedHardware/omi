# Fence Pusher originals and verify the legacy drain

[Manual merge](../conversation-lifecycle.md#manual-merge-and-live-audio) still ships in
[registration only](2026-12-23-listen-merge-writers.md#stage-1--register-writers) with an empty receipt.
The batch projection lease can be absent or expire. Pusher now takes a separate non-expiring
writer token before buffering the first linked durable PCM frame. This adds one transactional
source read/update at attachment and another at settlement per socket binding, including
rebindings. Listen and Pusher share the same revision. Pusher can receive a relay after Finish,
but a merge claim, removal or missing source refuses attachment. Registration failure closes
the socket without a custody ACK. Pre-ID audio stays unlinked.

A switch flushes the old binding before release. At shutdown, settle before signalling the
other socket tasks to exit. An outstanding window, cancelled upload or uncertain write leaves
the token in place. The durable originals and manifests allow projection to be rebuilt.
Both writers restart expired Firestore transactions with a fresh ID. Warnings include a bounded
reason without a document path. An uncertain Listen reconnect starts a fresh generation.
With enforcement on, an unresolved token makes a manual merge retry for up to six minutes,
then release the claims and leave both conversations separate. See
[uncertain writer repair](2026-12-23-listen-merge-writers.md#uncertain-writer).

## Release audit before activation

Follow the [fleet and exit checks](2026-12-23-listen-merge-writers.md#release-verification).
Include all pre-fence Pusher processes through this rollout. Keep Go writers off the write path
until independently fenced. Verify every merge admission and worker path honors the snapshot,
including any Go traffic, before switching on. Stop on unknown coverage. Keep the durable outbox on.

Record the latest confirmed legacy exit in `last_exit_at`. Document in `storage_drain_ref` how
Release ruled out still-completing requests and resumable uploads after all legacy producers
stopped, including retries and disconnected holds. Record that boundary in `storage_settled_at`.
A pod shutdown request, client timeout or quiet listing alone is insufficient. Use timezone-aware
timestamps throughout. Obtain a read budget before collecting either inventory.

After that boundary, take complete inventories for the same database and buckets. Pin immutable
exports, scope, pagination completion, capture times and report under `uploads_ref`. Keep private
exports and the disposition ledger outside the repository. Run from `backend/` on these JSONL files.

- `routes.jsonl` contains every raw_live_routes row with bucket, path, conversation_id, published_for,
  pending_for and receipt where present. Never filter by a publication or pending field. A regional
  route lacking a matching published receipt is a finding, even if it has no pending marker.
- `objects.jsonl` combines both complete private raw-live/ and audio-outbox/ LISTs with bucket, name
  and metadata. The audit identifies custody manifests by `metadata.format` equal to
  `audio-custody-manifest-v1`.

Before freezing the files, sort each by the shared pack directory between the first and last
slash (Unicode order). Use `path` for private routes and `name` for objects. Regional rows may
appear anywhere. The audit reads both files once and joins one pack at a time.

Count each private reservation, raw-live object and custody manifest once. A reservation matches
only the exact private object path, including any `.enc` suffix. Media can exist without a
reservation. Each pack needs one media object and one manifest to match both records. Framed
media must name that manifest. For unframed media without an explicit path the filename digests
can differ. Missing or ambiguous pairs require inspection. The join checks presence only.

```sh
python scripts/audit_listen_merge_drain.py --routes routes.jsonl --objects objects.jsonl \
  --private-bucket PRIVATE --regional-bucket REGIONAL 2>findings.txt
```

Exit 1 with a JSON report means findings. Any error or missing report invalidates the run.
Findings give the one-based line in the frozen input. Look up `regional` and `private-route` in
`routes.jsonl`, and `private-media` and `private-manifest` in `objects.jsonl`. Resolve each
reported line exactly once, including both sides of a mismatched pair.
Count a verified repair as `recovered`. Count a proven safe exception such as an empty reservation
with no retry, or reviewed owner erasure, as `explained`. Never explain away unrepresented media,
an outstanding marker, an unknown outcome or a missing page. Check exact generations on repairs.
Live writes during the scan need rechecking against their writer and final publication.

For each destination record `started_at`, `complete: true`, the reported `examined` and `matched`,
the two disposition counts and an immutable `dispositions_ref` for any findings. Use scopes
`all_regional_routes` and `all_private_reservations_media_manifests`. Reconcile the report with the source inventories
and independently review each disposition. Validate the [candidate receipt](../../../tests/unit/fixtures/listen_merge_drain.py)
offline, then use a separate reviewed change for activation. The verifier checks accounting and order.
It cannot authenticate the referenced records. Follow the existing [rollback](2026-12-23-listen-merge-writers.md#rollback)
and leave pending jobs protected.

For reviewed regional findings, use the [private route repair](2027-01-01-regional-route-repair.md).
