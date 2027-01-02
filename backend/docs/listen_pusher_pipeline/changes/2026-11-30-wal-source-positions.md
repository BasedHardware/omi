# WAL source positions (SCA-5807)

The phone can negotiate a duplicate check on the existing upload. A completed
receipt still requires the native record's completed processing obligation,
current owner, privacy generation, immutable backing generations and terminal
replay handle. Each original frame must occupy one independently witnessed
position and have the same SHA-256, encoded length and sample duration as the
admitted frame. An admitted slice must cover the entire frame. No PCM
alignment or wall-clock search runs in this comparison.

## Wire and capture

The additive `position` member in each file of `X-Omi-Capture-Evidence`
contains the sealed file digest and samples per frame. A ring claim adds the
physical device key (SHA-256 of the device identifier), incarnation, first
sequence, offset and complete frame count of each successive record. Zero
counts advance the record sequence without consuming audio. The file's frame
count bounds the last record. All-empty ranges remain phone-disk custody
markers and never upload. The drain limits each new table to 512 records so one
file fits the existing 4096-byte header. Upload grouping accounts for the
actual encoded header and groups negotiated files together.

Firmware reports a mark after committing its prefix. The next eligible
`capture_evidence_frame` can carry a retrospective `ring_mark` on the same
capture root and epoch. It maps the earlier original frame ordinals to the
ring records. The phone requires two validated marks on one connection,
continuous complete single-fragment frames, and an unbroken recording and
account. A separate INFO notification must cover the closing sequence with a
read frontier at or before the opening mark. This rules out a suppressed
interval that resumed after overwrite or advance. Across a multi-record
commit, the observed encoded lengths must
force identical record boundaries when packed from either end. An ambiguous
cut, missing mark, evicted evidence or missing carrier leaves that mapping
unknown. A drained range can inherit the live recording session only when
every nonempty record agrees with that owner's witnessed geometry. An unbound
drain has no cross-record lookup.

A streaming phone microphone counts mono PCM16 samples before socket/WAL
fan-out. Its sample epoch rotates on source restart or interruption, while the
existing S1 root and frame numbering keep their released semantics. A partial
frame spanning an interruption or padded at stop prevents a whole-file sample
claim. The server compares samples using the archived original packet digest
and the independently received sample position. It supports uncompressed
PCM16 and qualified Opus backing. Native Transcribe Later produces only a
file, without a corresponding live stream. It remains on its existing upload
path. Historical WALs receive no inferred coordinates.

## Receipt and measurement

The duplicate branch precedes handoff even when both are enabled. The existing
transactions preserve one custody owner per record: a handoff receipt blocks
a new duplicate settlement, and a duplicate-settled record blocks new handoff
admission. The existing response has one status
for a whole bundle. A partial file, an unproven sibling or a conflicting
placement prevents a new duplicate receipt for that bundle. The existing
handoff and coverage paths then decide its disposition. Replays use the
owner-scoped content handle and stored claim digest. The accepted S1 digest
also permits a retry after app rollback. Erasure, merge and concurrent writes
retain their existing transaction fences.

Use the duration-weighted drain share from the backend-sync scrape:

```promql
sum(rate(omi_record_wal_handoff_duplicate_source_seconds_total{kind="drain",outcome="matched"}[1h]))
/
sum(rate(omi_record_wal_handoff_duplicate_source_seconds_total{kind="drain"}[1h]))
```

Fixed outcomes are `matched`, `unknown` and `conflict`. The same counter has
`live` and `mic` kinds. Unknown includes valid claims reaching registered
record routing with no target, source attestation, complete inventory or
admitted slice. A byte mismatch or contradictory position is a conflict.
Partial files contribute their individual frame durations. Exact terminal
receipt replays do not resample. Other retries each contribute an observation.
These counters describe claimed upload attempts, excluding earlier HTTP
refusals and files held on a phone. No hardware or fleet yield has been
measured for this change.

## Controls and rollback

- The cached mobile kill flag `mobile-wal-source-positions-off=true` suppresses
  new position claims and live mark transmission. Missing or false enables the
  feature. Restoring false resumes eligible new evidence. A saved table
  survives either setting.
- `RECORD_WAL_SOURCE_POSITIONS_ENABLED=false` restores the previous server
  comparison and stops new position measurement. Apply it on listen to
  suppress the new immutable frame fields and on backend-sync to stop new
  position settlement. Missing or true allows both. Existing receipts remain
  readable during rollback.
- A negotiated upload runs the new comparison when it qualifies for position
  settlement. Writing a receipt requires backend-sync and Release's existing
  `RECORD_WAL_DUPLICATE_SOURCE_FENCE_VERIFIED=true` and an explicit
  `RECORD_WAL_DUPLICATE_PERCENT` cohort (1, 10, 50 or 100; unset is 0). The
  fence alone qualifies the source. Outside the cohort, position proof reads
  run only when envelope handoff settlement is enabled, to screen for conflicts.
  Shadow windows still restrict writes. Handoff may be on. Historical claims
  retain the old dark default and handoff exclusion. Release must still qualify
  retention, erasure and merge writers before setting the fence.

The source inventory keeps the existing bounded read budget and completed
record prerequisites. Suppressed marks during catch-up, loss of the final mark
carrier, unsupported storage formats and larger inventories can all limit
yield. The separate legacy cleanup owns those files. The header and immutable
manifests carry the new metadata over existing routes.
