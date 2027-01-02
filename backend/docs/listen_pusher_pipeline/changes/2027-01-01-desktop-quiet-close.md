# Close desktop recordings after their socket ends

Teardown finalized a live desktop recording only on a 1000 close with words or photos. Any other close
(1001, 1006, a killed process, or a clean close with nothing heard) left the row `in_progress` with no later owner.

Desktop quiet checks roll out in two releases under SCA-12138. The worker/reader release first makes every
quiet-check worker and reconciler accept `desktop`; job creation stays gated (`ARM_QUIET_SOURCES`) and no
listener arms desktop yet. The later arming release adds `desktop` to `ARM_QUIET_SOURCES` and the listener
source lists, so mono `desktop` recordings arm the same durable [quiet check](../record-admission.md) as `omi`
and `phone` at session setup and every socket exit. That release merges only after every quiet-check worker
serves the acceptance release, so an older worker can never retire a new desktop check as unsupported.

- **With words or photos:** a 1000 close still finalizes at once. Every other close finalizes after the quiet timeout and
  the five-minute recording lease both expire.
- **Empty:** desktop empty rows stay `in_progress`. Extending automatic empty-row deletion to Mac recordings has no
  recorded David yes, so this change never deletes a desktop row, including in the Lifecycle V2 serve path.
- **Reconnects:** a Mac that comes back renews the lease, and the check waits again.
- **Older rows:** recovery admits a desktop row only if a quiet check armed it (stamped `listen_quiet_timeout_seconds`),
  so a deploy does not finalize history.
- **Recording seal:** rows owned by Go are refused when the check arms, wakes and finalizes. A row with registered
  audio (including live-archive writers or revisions) is never deleted here; its seal owner still closes it.
- **Rollback:** if inline processing fails and the row returns to `in_progress`, its desktop quiet check is restored
  exactly as for `omi` and `phone`.

`LISTEN_QUIET_FINALIZATION_ENABLED=false` turns this off for every source. Coverage:
`tests/unit/test_conversation_quiet_finalization.py` and `tests/unit/test_conversation_lifecycle_contract.py`.
