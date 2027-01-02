# Close every desktop recording after its socket ends

Teardown finalized a live desktop recording only on a 1000 close with words or photos. Any other close
(1001, 1006, a killed process, or a clean close with nothing heard) left the row `in_progress` with no later owner.

Mono `desktop` recordings now arm the same durable [quiet check](../record-admission.md) as `omi` and `phone`, at
session setup and at every socket exit.

- **With words or photos:** a 1000 close still finalizes at once. Every other close finalizes after the quiet timeout and
  the five-minute recording lease both expire.
- **Empty:** the row is deleted after the same wait, only if it never registered audio and storage holds none. This also
  needs `QUIET_EMPTY_EXIT_ENABLED`, which defaults off and is on in production; without it the row stays open.
- **Reconnects:** a Mac that comes back renews the lease, and the check waits again.
- **Older rows:** self-heal admits a desktop row only if a quiet check armed it, so a deploy does not finalize history.
- **Recording seal:** rows owned by Go are refused when the check arms, wakes and finalizes. A row with registered
  audio is never deleted here; its seal owner still closes it.

`LISTEN_QUIET_FINALIZATION_ENABLED=false` turns this off for every source. Coverage:
`tests/unit/test_conversation_quiet_finalization.py`.
