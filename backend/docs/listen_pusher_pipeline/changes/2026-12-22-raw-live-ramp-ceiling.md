# Raw-live regional routing gets a lower-only runtime ceiling (SCA-6559)

New raw-live reservations now use `min(AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT,
ceiling)`, where the ceiling is `rollout_cohorts/_ramp_ceiling`. Operators can
write only 0. Stored reservations, discovery, erasure and WAL routing are
unchanged. Each process caches the document for 30 s on the rollout executor; a
decision never uses a value older than 60 s while reads succeed. Read errors hold
the last value only while the last successful read is at most 5 minutes old, then
use the private bucket until a read succeeds. A process that never read it uses
the private bucket, as does a value older than 60 s whose refresh is still queued.

Go `pushd` (shadow, custody off) and `listend` direct (not configured) do not
read the ceiling. Either must before it serves raw-live writes.

Operation and readback: [raw-live custody](../../runbooks/sync-ingest-archive.md#raw-live-custody).
