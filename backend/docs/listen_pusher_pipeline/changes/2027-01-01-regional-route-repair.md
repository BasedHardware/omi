# Repair an explicit list of regional reservations

Release runs `python -m scripts.repair_regional_routes` from the backend image in a
single worker with the attached backend-runtime service account. Use the normal
production encryption and canonical bucket bindings. Both dry run and apply use
that runtime identity. Never download media to an operator machine. No service
calls this command. It cannot enable merge or certify the fleet drain.

## Private input

Mount a mode 0600 JSON file on private storage. The top-level keys are
`database` (full Firestore resource for production omi-uc1), `bucket` (configured
regional destination), and `entries` (one to 5,000 unique reservations, up to 16 MiB
total). Each entry requires `uid`, `conversation_id`, exact reserved media `path`
and one `action`. Keep identifiers, evidence and journals internal. The job emits
counts only. Do not attach its files to a public PR.

- `publish` requires `media_generation` and `manifest_generation` as decimal strings
  from the inventory. The command verifies both generation-pinned plaintext hashes
  after decryption, the filename, owner, media binding and frame table.
- `rebuild` requires `media_generation`. Only an absent manifest is eligible.
  Release can submit the full media-only list. A zero gap count allows jitter
  up to 2 ms, so it cannot prove interior starts. Listen's sample-clock evidence,
  capture hash, one frame (or two length-delimited Opus packets with both
  endpoints), exact sample count and byte boundaries must agree. A Pusher
  aggregate count alone, arrival clock, shared frame identifiers, gaps or
  ambiguous packet boundaries leave the pack untouched. No new original is stored.
- `clear` requires `pending_for` and a private `proof` object. Record `state` as
  `running` to count a live process without changing the marker. For `exited`,
  supply the exact Firestore route update timestamp as `route_version` (RFC3339,
  full precision), process incarnation as `process`, timezone-aware `exited_at`
  and `drained_at`, and nonempty immutable evidence references `binding_ref`,
  `exit_ref` and `drain_ref`. Release must independently verify the binding to
  this exact reservation, the process exit and settlement of all attempts,
  including outstanding requests and resumable uploads. The row stores no
  process identity. The command checks the attestation fields, order and row
  version. It cannot authenticate the evidence behind those references.
  A time correlation, pod age or quiet LIST alone is insufficient. Leave proof
  absent for an unknown writer. The command also requires no active token and
  checks both pack directories for all generations in private and regional
  storage, including different digests. Never clear just because a retry is old.

## Execution and recovery

Use a persistent, encrypted POSIX volume supporting exclusive creation and fsync.
Keep the journal directory mode 0700. Use a fresh filename for every apply.
Run first without writes, review counts and evidence, then run the same list
with apply only under Release approval.

```sh
python -m scripts.repair_regional_routes --input "$PRIVATE_INPUT"
python -m scripts.repair_regional_routes --input "$PRIVATE_INPUT" --apply --journal "$NEW_JOURNAL"
```

The command performs point reads only in Firestore. Each write transaction
rechecks account privacy, deletion, conversation, tombstone, merge, writers
and reservation under the owner gate. An empty check costs at most eight
single-result LISTs across plan and apply. No object is overwritten or deleted.
Publication and reconstruction both require the owner's current protection
level to match the stored pair. Leave any mismatch for a separate migration.
The before-state and intended change are synced before each mutation.

Check every refusal. An uncertain outcome or job failure needs reconciliation
against the journal and live generations before retry. A successful manifest
creation followed by a refused publication leaves that immutable object in
place. On a fresh inventory submit the verified pair as `publish`. Repeating a
completed entry does nothing. Submit new pending markers on a fresh list with
fresh process evidence. Neither script nor operator should infer that clearing
a marker proves audio coverage.

For rollback, keep merge paused. Use the private journal to compare each live
route against its recorded before-state plus the intended patch with
`pending_for` removed. Under the same transaction fences restore only the
three routing fields to their prior values when the repair still owns the
exact change. Skip any changed, claimed or deleted row. Never recreate a
route or remove an object. A newly created manifest remains immutable and
unpublished after rollback. Retain the restricted journal through verification
and dispose of it under the incident evidence policy.
