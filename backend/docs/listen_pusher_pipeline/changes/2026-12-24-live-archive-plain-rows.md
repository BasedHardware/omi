# SCA-10898 · Fill existing conversations without a card

The archive repair operator can fill a plain conversation in place. The
conversation list must already show it, and its Home visibility must stay
the same: before spending, and again on each transaction. Home hides a
failed plain row, so the repair leaves its failure in place. A missing claim on a recording returns
`would_add_item` because the recording is hidden and a future re-derive
can publish its speech as a new card. No builder work is queued.

For visible plain conversations the operator uses the first-party silent
summary stage with preview inputs. Existing notes bypass it. Only missing
note fields and a missing title can be filled. Existing Home display data
is refreshed without changing sort keys. A notes intent without a result
requires investigation (`notes_uncertain`). Resume reuses staged words and
notes. Settle and undo check the whole document.

Operator only, no flag or ordinary traffic change. Local coverage lives in
`tests/unit/test_repair_live_archive.py`.
