# A kept source costs no minutes, and an exclusion list decides first

`SYNC_BRIDGE_CUSTODY_KEEPS_SOURCE_OWNERS` lets an upload finish after v3 custody refused to join its recording to the
live one. The upload then charged all its speech, often weeks after the person recorded it. Three things change
([contract](../sync-and-recovery.md)):

- **Exclusion list.** `SYNC_BRIDGE_CUSTODY_KEEP_EXCLUDED_OWNERS` wins over tags, `pct:<N>` and `*`. It must carry its
  own count, so a value that was cut short admits nobody instead of whoever fell off the end.
- **Legal hold.** It is read live, once, at the moment an upload would be let through. Active: the upload stays as it is
  and the ordinary retry asks again. Unreadable: raised as an outage, so projection waits instead of parking the unit
  and a notes job retries without spending one of its three refusals.
- **No charge.** The receipt that lets the upload finish also marks its content ledger `allowance_waived`, in one
  transaction. Accounting and the usage commit both honour the mark, the commit from its own transactional read. A
  retry, a second worker, a partial that completes later and a corrected speech count all charge nothing.

An upload the bridge did not keep is accounted exactly as before. Go never runs this bridge and never charges these
uploads, so it needs no counterpart.

Rollout, in this order (an older worker knows neither the list nor the free charge):

1. Empty the owners setting on backend, backend-integration, backend-sync and backend-sync-backfill.
2. Deploy this code to all four and check that no older revision serves.
3. Connect the exclusion list on all four and read it back: its count must match its tags.
4. Set the owners setting to what it was.

Between steps 1 and 4 nobody is admitted. Waiting uploads stay and are asked again, but a notes job whose upload had
already finished gives up after its third refusal, as it does for everyone outside the cohort, and later speech is what
wakes it. Keep the gap short. Both settings are read from the environment, so every later change to the list needs a
new revision on all four. Undo: empty the owners setting. Marks already written stay, so nothing is charged afterwards.

Checked by `tests/unit/test_sync_custody_keep_allowance.py`, `test_sync_custody_keep_telemetry.py` and
`test_sync_pending_live_bridge.py`.
