# Erase held source copies after a deletion

Held audio keeps its original in `chunks/{uid}/cap-held/` until it is transcribed, and a slow rotation erases it days
later. Deleting a conversation did not touch that copy. When the conversation was deleted before its transcription, or
only Python had its upload record, the copy stayed for good: Go kept it for a part without words, and Python erased
the one record that linked the two.

A purge now owes an erasure row (`database/held_copy_deletions.py`, stored beside the purge obligations) before it
erases anything. A cancelled upload owes one in the commit that fences it. Python releases the copy in the transaction
that erases the upload record. Go reports `released` when the owner has deleted every part without words, and
`released_by` with their conversation ids (migration 023). `utils/sync/held_copy_deletion.py` runs the rows on every
cap-hold sweep: at once, then after 1, 6 and 24 hours, because Go erases in its own time. One owner can hold many
copies, so a sweep stops between two of them when its minute is up, and the next one goes on from there. An erasure
that fails is tried again every 15 minutes, and once a day after the first day. The oldest one is in the metric.

A copy stays when a living conversation can still need it: another part waits for its words, holds speech that
recognition could not read or is under recovery, a card claims the recording, or the recording was merged. Its hold
row says why (`held_copy_kept`). An upload that loses a part without a result never completes, so the slow rotation
asks for a `shared` copy again on each round, and the copy goes once every remaining part has its words. The
conversation's row is gone before its purge runs, so every tombstone, in Python and in Go, now names the
conversation that took it in (`merged_into`, null for none) and the cards that claimed it (`claimed_by`). A tombstone
without `merged_into` proves nothing, so that copy stays: an older worker wrote it, or the row was already gone, as
when a second phone deletes a card that a manual merge removed. A merge is not a deletion: the end of the merge chain
gives the date. A manual merge purges the rows merged earlier into its source at once through `purge_batch_owner`,
which marks the copy before it erases a part that a living conversation still needs. If another purge took the job of a
part, and with it the names, the copy stays, as `unknown` or `shared`. When a manual merge or a data-protection purge
erases a whole upload record, its copy stays without a reason.

Held audio is admitted first, and its hold names the upload a moment later. A purge in between finds no hold to mark.
So whenever a deleted part still owes words to a living conversation, the purge also writes the reason on the upload
record (`batch_pipeline_*_intakes.held_copy_kept`), in the commit that finds it and before the upload loses the part.
Every later release reads it there. A missing upload record releases nothing. An older worker ignores the field.

Projection can reach a part after its tombstone is written. It drops the words and can finish the upload, so a finished
upload does not prove that every part has its words. A part whose words were dropped counts as one without words. The
slow rotation checks this too, because it can come before the purge, and the Go merge worker purges no Python rows. It
writes no reason there. It reads the upload before the hold, because a purge marks the hold before the upload loses the
part, and a release refuses if the hold was marked meanwhile. It asks again on each round, and the copy goes once the living conversation is deleted.

Deleting the last card of a v3 recording purges the recording itself. That purge used to skip the batch records unless
the recording had custody, so an upload still waiting for its words kept its copy. `claim_audio_purge` now owes the
batch purge for every owner with a copy behind an unfinished upload, whether or not that upload names the recording. So
such an owner's other recordings wait for one batch purge too, about 80 reads for an owner with one upload and more
with every batch row the owner has. Asking first which uploads name the recording would need all their parts inside
the claim's transaction.

Copies that no delete touched keep their place in the slow rotation. Every erase rechecks the legal hold and takes the
background gate from [the earlier change](2026-12-24-background-erase-gate.md), so live audio stays open.

Only conversations deleted since `HELD_COPY_DELETIONS_SINCE` (default 2026-12-30) lose their copy. The date must be
later than the end of this rollout: an older worker's deletion does not say who still needs the audio. Older ones, and those with no readable deletion date, stay and are counted, as
`shared_before_cutoff` when another part of the upload needs the audio too. The limit looks at the conversations that
the upload still names when its copy is released. A part that an earlier deletion took out of the upload no longer
counts, whatever its date. The value `all` removes the limit. A copy without words
stays even then if an older worker wrote the tombstone, or Go erased a part without words before migration 023: nothing
says that no living conversation needs it. If that older Go worker had counted the part as published, though it held
speech without text, the copy goes, as in the slow rotation today. Copies whose upload record was erased before this
change carry no proof of a deletion and are not covered.

Deploy order is free. An older Go worker sends no `released`, and the copy waits as `go_outdated`. An older Python
worker can erase a released copy and leave its reservation, which the next allowance read drops as `abandoned`.
Covered by `scripts/deleted_held_copy_emulator_test.py`, `tests/unit/test_held_copy_deletions.py` and, with the real
projector, `tests/integration/test_held_copy_shared_upload_firestore.py`.
