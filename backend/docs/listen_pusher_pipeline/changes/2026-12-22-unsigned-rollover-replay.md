# Old rollover uploads without a capture manifest (#29267)

A phone may retry a WAL for a later conversation while still naming the
first session of the recording. After six hours the phone can omit the
signed capture manifest. With live discovery off, that upload could reach
the ordinary archive path. With discovery on, a complete legacy S1 claim
could itself cause a conflict.

## Rule

`RECORD_WAL_UNSIGNED_ROLLOVER_OWNER_KEY` defaults empty. Only one exact
lowercase SHA-256 digest of the authenticated QA owner ID selects this
check. It also requires live owner discovery, backend-sync and a nonzero
[packet enforcement percentage](../record-seal-and-scheduling.md#native-record-wal-packet-hash-diff)
in enforce mode. The named QA owner may be outside the percentage. The
percentage alone does not grant this path to anyone. The signed selector
is independent. The production backend-sync overlay pins both selectors to
version 2 of the same Secret Manager resource, `RECORD_WAL_ROLLOVER_S1_OWNER_KEY`,
for one QA owner. The two environment variables have separate version pins.
No account identifier or digest belongs in the manifest.

- Require a signed-in mobile upload with one explicit target, original
  session and device. Require one exact legacy S1 capture evidence header
  and no capture manifest or WAL retry marker. Preserve existing decisions
  for headerless requests, rejected manifests, signed uploads, unrelated
  sessions and discovery off. No new discovery reads are added.
- Check both completed native conversations, user-scoped session bindings,
  common recording origin, source, device, positive Python epoch, live
  consent, deletion fences and privacy generation. Require a closed target
  with its landed seal on every committed unit and the projection witness.
  The upload, server finish, seal and matched frames must be over six
  hours old. Use the existing recording time allowances at the edges.
- Derive disjoint generation-specific raw-live slices from committed job
  manifests. An intake attestation must agree. Require unique anchored
  placement of every mono 16 kHz Opus packet with consecutive source
  ordinals for its root and clock epoch. The entire S1 claim must agree.
  Sparse receipt coordinates and digest must independently agree.
- Read the matched raw packs with both generation preconditions. Check
  the plaintext digest, frame lengths and packet hashes, and reconstruct
  the full file hash including every four-byte length prefix. Recheck
  the inventory, authority snapshot and flag before returning the existing
  completed job. The proof shares one slot, five seconds, 48 MiB and 600
  objects. Each matched pack is capped at 8 MiB.
- Missing or ambiguous evidence, changed data, new speech, pressure or
  expired status cannot authorize an acknowledgement. No alias, claim,
  new job, receipt, append, close or deletion is made by this check.
  Novel audio needs separately reviewed intake with independent custody,
  deduplication and deletion safeguards. A lost reply requires full proof
  again.

## Reach

Position and ring claims, coverage recovery handles or file IDs (including
those generated for eligible coverage clients), journal states `recovered`
and `mixed`, end checkpoints, Go pins and coalesced jobs remain excluded.
Chunk-only records have no raw-live slices. A match only proves the exact
files in this request. This cannot restore missing audio or prove the
rest of a recording.

## Observation and rollback

On both upload routes the expired session mismatch counter
`omi_record_wal_handoff_rollover_total{route,outcome}` uses `unsigned_`
for selected strict unsigned candidates, including pre-proof skips and
proof refusals. Only the original completed HTTP 202
can count as `unsigned_replayed`. The signed S1 and other outcomes keep
their names. Three families of 27 outcomes on two routes bound cardinality
at 162 pairs. Use `outcome=~"(s1_|unsigned_)?replayed"` for total replays.
Early routing, privacy and pre-handler responses outside the mismatch
branch retain their existing counters. Counts include retries.

For rollback, pin only `RECORD_WAL_UNSIGNED_ROLLOVER_OWNER_KEY` to version 1
(the inactive value) in `backend/deploy/runtime_env/prod.overlay.yaml` and
its approved binding in `backend/tests/unit/test_render_backend_runtime_env.py`.
Leave the signed selector at version 2. Regenerate the manifest with
`python backend/deploy/compose_runtime_env.py` and run it again with `--check`.
After approval and normal deployment through `gcp_backend.yml`, verify both
version references on every serving backend-sync revision without reading
the secret. Never disable or rotate the shared secret for this rollback.
Check both routes for timeouts, read cost, latency and memory.
[Regression cases](../../../tests/unit/test_record_wal_unsigned.py) use
in-memory state and synthetic bytes. Real device reach remains unknown.
