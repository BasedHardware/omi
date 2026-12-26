# A kept source costs no minutes, and an exclusion list decides first

`SYNC_BRIDGE_CUSTODY_KEEPS_SOURCE_OWNERS` lets an upload finish after v3 custody refused to join its recording to the
live one. The upload then charged all its speech, often weeks after the person recorded it. Three things change
([contract](../sync-and-recovery.md)):

- **Exclusion list.** `SYNC_BRIDGE_CUSTODY_KEEP_EXCLUDED_OWNERS` wins over tags, `pct:<N>` and `*`. It must carry its
  own count, so a value that was cut short admits nobody instead of whoever fell off the end.
- **Legal hold.** It is read live, once, at the moment an upload would be let through. Active or unreadable: the upload
  stays as it is and the ordinary retry asks again.
- **No charge.** The receipt that lets the upload finish also marks its content ledger `allowance_waived`, in one
  transaction. Accounting and the usage commit both honour the mark, the commit from its own transactional read. A
  retry, a second worker, a partial that completes later and a corrected speech count all charge nothing.

An upload the bridge did not keep is accounted exactly as before. Go never runs this bridge and never charges these
uploads, so it needs no counterpart.

Rollout, in this order: create the exclusion list as a secret, connect it on backend, backend-integration, backend-sync
and backend-sync-backfill, read it back there, and only then deploy this code. Without the list nobody is admitted, so
the current cohort pauses too; its uploads wait as everyone else's do and nothing is lost. Give minutes back last, once
every worker runs this version: an older worker still charges. Undo: empty the owners setting. Marks already written
stay, so nothing is charged afterwards.

## Giving back what was already charged

`scripts/return_kept_source_minutes.py` finds the uploads charged before this version only because their source was kept
(charged more than an hour after their text was saved, or with text from before `--since`). Counting is the default and
writes nothing. Writing needs `--apply --approved UPLOADS:SECONDS` and is refused when more is found than was approved.
Each upload is one transaction: the same seconds leave the hour, its plan bucket, the month and the day, and the ledger
gets `allowance_returned_seconds`, `allowance_returned_at` and `allowance_waived`, so neither a rerun nor a later
correction changes them again. A charge that cannot be proven to the second, or that would push a counter below zero,
is left alone and counted. Accounts on the exclusion list or under a legal hold are only counted. Fair-use windows are
rolling and are not rewritten. Run it only after every worker carries this version.

Checked by `tests/unit/test_sync_custody_keep_allowance.py`, `test_sync_custody_keep_telemetry.py`,
`test_sync_pending_live_bridge.py`, `test_return_kept_source_minutes.py` and the emulator proof
`tests/integration/test_return_kept_source_minutes_firestore.py`.
