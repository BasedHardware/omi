# Erase held source copies after a deletion

Held audio keeps its original in `chunks/{uid}/cap-held/` until it is transcribed. A deletion releases that copy
together with the conversation, once the checks below pass.

A purge owes an erasure row (`database/held_copy_deletions.py`, stored beside the purge obligations) before it
erases anything. A cancelled upload owes one in the commit that fences it. Python releases the copy in the transaction
that erases the upload record. Go reports `released` when the owner has deleted every part without words, and
`released_by` with their conversation ids (migration 023). `utils/sync/held_copy_deletion.py` runs the rows on every
cap-hold sweep: at once, then after 1, 6 and 24 hours, because Go erases in its own time. One owner can hold many
copies, so a sweep stops between two of them when its minute is up, and the next one goes on from there. An erasure
that fails is tried again every 15 minutes, and once a day after the first day. The oldest one is in the metric.

A copy stays when a living conversation can still need it: another part waits for its words, holds speech that
recognition could not read or is under recovery, a card claims the recording, or the recording was merged. Its hold
row says why (`held_copy_kept`). In doubt the copy stays. An upload that loses a part without a result never
completes, so the slow rotation asks for a `shared` copy again on each round. It releases the copy when the upload
record shows that every remaining part is published with its words, or silent, and until then the copy stays. The
conversation's row is gone before its purge runs, so every tombstone, in Python and in Go, now names the conversation
that took it in (`merged_into`, null for none) and the cards that claimed it (`claimed_by`). A tombstone without
`merged_into` proves nothing and releases nothing. A manual merge moves the words, names its target in
`transcript_corrections_moved_to` and removes the source's row a moment later (a source bound to a Go session keeps
its row and gets `sync_merged_into`). A deletion in between reads the target from the first field. A merge is not a
deletion: the end of the merge chain gives the date. A manual merge purges the rows merged earlier into its source at
once through `purge_batch_owner`, which marks the copy before it erases a part that a living conversation still needs.
If another purge took the job of a part, and with it the names, the copy stays, as `unknown` or `shared`.

One unit can hold the speech of two recordings. Until projection sorts its words (`conversation_ids`), a unit names the
recording that it begins in, unless the upload was made for one conversation (`target_conversation_id`). So when a
deletion takes a unit without words and without such a target, nothing proves that it took no living speech, and the
copy stays as `unknown`, also after the other parts have their words.

The binding of every part names all the original parts of its upload (`projection_binding.segment_ids`). A purge
records on the upload which parts it asked about before the upload lost them (`held_copy_checked_parts`), and no
release that a deletion causes goes ahead while a binding names a part that the upload has lost and no purge has
checked, or while a job has no usable binding (`unknown`).

Held audio is admitted first, and its hold names the upload a moment later. A purge in between finds no hold to mark.
So whenever a deleted part still owes words to a living conversation, the purge also writes the reason on the upload
record (`batch_pipeline_*_intakes.held_copy_kept`), in the commit that finds it and before the upload loses the part.
Every later release reads it there. A missing upload record releases nothing. An older worker ignores both fields and
keeps them when it trims the upload.

Projection can reach a part after its tombstone is written. It drops the words and can finish the upload, so a
finished upload does not prove that every part has its words. A part whose words were dropped counts as one without
words. The slow rotation checks this too, because it can come before the purge, and the Go merge worker purges no
Python rows. It writes no reason there. It reads the upload before the hold, because a purge marks the hold before the
upload loses the part, and a release refuses if the hold was marked meanwhile. It asks again on each round, and the
copy stays while the living conversation exists.

Deleting the last card of a v3 recording purges the recording itself. `claim_audio_purge` owes the batch purge under
the same conditions as before, mostly for a recording with an original on the phone, and that purge releases the copy.
For any other recording this change starts no batch purge, because one unit can hold the speech of two recordings and
the purge would take the living one's part as well. If its unit already had a result, projection drops the words and the
copy goes with the slow rotation. If the unit still waited for its result, it is blocked for good, the upload never
completes and the copy stays. Both are as before.

Copies that no delete touched keep their place in the slow rotation. Every erase rechecks the legal hold and takes the
background gate from [the earlier change](2026-12-24-background-erase-gate.md), so live audio stays open.

`HELD_COPY_DELETIONS_SINCE` (default 2026-12-30) is the first deletion date that releases a copy. The date must be
later than the end of this rollout, because the checks need the fields that this version writes. The limit looks at
the conversations that the upload still names when its copy is released. A Go upload also has to name the
conversations that asked (`released_by`). One case needs no date: every part of a Go upload is published or silent,
and Go names the conversation of every part that it erased. The slow rotation erases such a copy anyway, and the
deletion does it at once. `off`, or any other value that is not a time, stops the releases, also of copies that are
marked `shared`. [The runbook](../../runbooks/held-content-acceptance.md) says what a stop does not reach, and
explains the reasons counted in `omi_held_content_copy_kept_total`.

An owner with no held audio pays for one query per purge run. The transaction reads each part's job and result once.

Deploy order is free. A copy waits as `go_outdated` for a Go worker that sends `released`. An older Python worker can
erase a released copy and leave its reservation, which the next allowance read drops as `abandoned`.

Covered by `scripts/deleted_held_copy_emulator_test.py`, `tests/unit/test_held_copy_deletions.py` and, with the real
projector, `tests/integration/test_held_copy_shared_upload_firestore.py`.
