# Late uploads from a recording that rolled over (SCA-9435)

After a silence rollover the phone keeps its first recording id, and that id's binding always names
the first conversation. An upload more than 1 hour old for any later conversation was therefore
answered 409 `session_mismatch` on every retry. Listen already stores the shared id on every
generation as `external_data.recording_origin_id`.

## Identity: `RECORD_WAL_ROLLOVER_IDENTITY_ENABLED`

On a binding mismatch the upload is accepted for proof when the target row belongs to this user,
its recording origin equals the sent id, its source and device match, cloud sync is on, and all of
its units are committed. These stay refused: a missing binding; a missing or different origin; any
target `record_wal_rollover.lifecycle_blocked` names (deleted, discarded, locked, deferred, custom STT,
either side of a merge, a merge plan or retained donors, audio removal pending, retained without
transcription) or a privacy-blocked one; another user's or device's id; a record with no units or an uncommitted unit.

Acceptance is proof only. It skips the raw archive, retained append, gap fill, partial wake and
every job redrive. A prior alias is answered only from a read-only completed status. Nothing on
this path can start transcription.

## Settlement: `RECORD_WAL_CLOSED_SETTLE_ENABLED`

When the strict check cannot prove an expired upload against committed units, run the existing
`record_envelope_v2` proof on preserved originals. Only `covered` goes on: re-read authority and the
completed, closed record in one transaction, apply the same lifecycle guard, store and verify the exact originals, mark the bundle
settled, then answer 200. Anything else keeps the phone copy and today's answer. An unproven file
never reserves quota. A record with a native manual stop is not settled, because custody advances
the upload revision its notes are bound to.

One proof runs per process, inside the existing 256 MiB, 8 object, 30 second read budget. Pending
custody limits and the uncovered memo still apply.

Every unproven result is remembered for the coverage memo's lifetime, so an hourly retry does not
decode again. The proof computes record features only for the hops it compares.

## Cost

No step calls a transcription provider or a model. Per 60 second file, calculated from the code:
about 50 Firestore reads plus one per unit, 11 writes, one stored object kept until the user erases
it, and up to 22 CPU seconds if reading a 1 hour unit takes 10 CPU seconds, twice (assumed). At
assumed list prices ($0.06 and $0.18 per 100,000 reads and writes, $0.000024 per CPU second,
$0.02 per GB-month) that is at most about $0.0006 per file, plus storage.

- Backlog of 52,000 files, one time: 52,000 x $0.0006 = $31 at 100%, $1.60 at 5%.
- Unproven files are proved again after 6 hours: 2,600 x 4 x $0.0006 = $6 a day at 5%.
- Upper bound if all 52,000 files an hour were new: 1.25 million x 5% x $0.0006 = $37 a day, or $7 at 1%.
  Raise settlement only when the counter times $0.0006 is under $20 a day.

## Rollout and rollback

Both switches default on and production sets no override, so **deploying this starts both steps**. It
must not merge before David approves. Each switch stops its own step. Both act only inside `SYNC_RECORD_COVERAGE_RECOVERY_PERCENT` (5%).
Settlement has its own smaller share, the constant `CLOSED_SETTLE_PERCENT` (1). It compares the same
uid bucket, so that 1% is always part of the 5%, and raising it takes a reviewed change. `RECORD_WAL_HANDOFF_ENABLED` stays off.

1. After deploy, read `omi_record_wal_handoff_late_upload_total{outcome}` for both steps.
2. `RECORD_WAL_SETTLE_SHADOW_PERCENT` can measure the proof for uids outside the 1%. On expired uploads
   it proves preserved originals, up to 10 seconds of proof each, and runs only while the settlement
   switch is on. Before, the strict check had already removed its input.
3. Raise the settlement constant while watching cost. Each settled file writes the single global
   capacity row twice, so 100% needs that row sharded first.

Set either switch `false` to stop it. Settled receipts keep answering completed. Tests:
[route and custody cases](../../../tests/unit/test_record_wal_rollover_identity.py). See the
[settlement contract](../record-seal-and-scheduling.md#native-record-wal-custody-handoff-phase-2-settlement).
