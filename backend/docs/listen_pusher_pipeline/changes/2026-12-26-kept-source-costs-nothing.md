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

Rollout: the exclusion list ships unbound, and without it nobody is admitted, so the current cohort pauses until a
separate change binds the value on backend, backend-integration, backend-sync and backend-sync-backfill. Its uploads
wait as everyone else's do; nothing is lost. Widen the cohort only after every worker runs this version: an older worker
still charges. Undo: empty the owners setting. Marks already written stay, so nothing is charged afterwards.

Checked by `tests/unit/test_sync_custody_keep_allowance.py`, `test_sync_custody_keep_telemetry.py` and
`test_sync_pending_live_bridge.py`.
