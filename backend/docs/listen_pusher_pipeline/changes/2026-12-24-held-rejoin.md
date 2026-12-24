# Held audio rejoin after a concurrent change

A late rejoin could recreate an erased conversation because it passed a stale
completed row to the lifecycle upsert. [Rejoin](../sync-and-recovery.md#held-audio-replay-acknowledgement)
now updates the existing owner row and settles the held jobs in one Firestore
transaction. It refuses a changed revision, a retention key of any value,
a deletion marker or a target that is no longer completed. A retry needs both
the job links and the matching unit receipt on an eligible conversation.

Targets with transcript corrections reject new merges with 409. This keeps
the original segment positions intact and the jobs held without new receipts.
Successful merges carry the stored title and overview through the Home write
hook and recompute recorded time from the merged speech in the same transaction.

[Route tests](../../../tests/unit/test_held_local_replay.py) and
[emulator races](../../../tests/integration/test_held_rejoin_emulator.py)
cover refusal, erasure and successful retry. No new flag or index is required.
Keep tagging paused pending independent review and Release verification.
If necessary, revert only this change before tagging and keep existing guards in place.
