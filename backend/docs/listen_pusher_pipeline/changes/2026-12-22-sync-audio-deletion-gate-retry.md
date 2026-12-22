# 2026-12-22: a deletion gate no longer costs a phone recording its audio (SCA-10493)

**Problem.** Phone uploads store their playback chunk in `Projector.persist_playback`. While any deletion holds the
owner's account gate, `owner_storage_write_gate` refuses that write with `DestructiveOperationInProgress`. Since the
[store retry of 2026-12-10](2026-12-10-batch-playback-store-retry.md) this step retries only the errors
`projection_exception_transient` claims, and it did not claim this one. The refusal was logged as
`sync: failed to store ...` and the receipt settled `ready` without audio. The upload then completed, so the phone
treated the recording as delivered.

**Change.** `projection_exception_transient` claims `DestructiveOperationInProgress`. The receipt stays `persisted` and
the existing retries run the step again on the same retained upload, for at most the existing 24 h bound. A gate left
behind by a crashed deletion expires after 6 h (`GATE_STALE_AFTER_SECONDS`).

**Real deletions still store nothing.** Every attempt checks again before it writes: a deleted account is refused by
the batch privacy fence and by the write gate, and a deleted conversation raises `playback target deleted`. The
conversation or account purge then erases the row, which ends the retries.

**What waits.** Until the gate opens, the upload reports `processing` and the conversation's enrichment waits with it.
The phone only polls that status; it does not upload again. The transcript is already saved, and minutes are charged
once, at completion.

**Not covered.** Chunks refused before this change. Live audio in `routers/pusher.py`, which still drops a session's
queue on the same refusal. Go needs no change: it has no port of the playback store step.
