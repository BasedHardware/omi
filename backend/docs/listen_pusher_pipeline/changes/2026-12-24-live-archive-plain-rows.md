# SCA-10898 · Fill existing conversations without a card

The archive repair operator can fill a plain conversation in place. The
conversation list must already show it, and its Home visibility must stay
the same before spending and on each transaction. Home hides a
failed plain row, so the repair leaves its failure in place. Discarded rows
always return `hidden`. A recording without claims otherwise returns
`would_add_item` because the recording is hidden and a future re-derive
can publish its speech as a new card. No builder work is queued.

For visible plain conversations the operator uses the first-party silent
summary stage with preview inputs. Existing notes bypass it. Only missing
note fields and a missing title can be filled. Existing Home display data
is refreshed without changing sort keys. The encrypted, expiring ledger
stores the notes intent before the call and the result afterward. An
intent without a result requires investigation (`notes_uncertain`).
Resume reuses staged words and notes. Settle and undo refuse a row with any later write.

New lines get their own speaker numbers and `speaker_id_scope`, so they never
join a voice already in the recording or its conversations. A recording with
a deleted part is refused. Settle waits for owed memories.

Operator only, no flag or ordinary traffic change. Local coverage lives in
`tests/unit/test_repair_live_archive.py` and
`tests/unit/test_repair_live_archive_notes.py`. The emulator proof
`tests/integration/test_repair_live_archive_firestore.py` runs it through the real commit hook.
