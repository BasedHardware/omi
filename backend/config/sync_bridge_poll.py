"""How often an enrichment row waiting on a pending live bridge polls again.

``utils.sync.bridge.resume_pending`` defers a sync row while its bridge is hidden
(``bridge_pending.MAX_WAIT_SECONDS``, 10 min from intake) or while its live target is
still ``in_progress``/``processing``. Nothing wakes the row when the target closes, so
the re-poll is the resume path.

- Inside the hide window the row polls every ``HIDDEN_POLL_SECONDS`` (30 s), clamped to
  the window's end, so a bridge that lands quickly resumes as fast as before.
- Past the hide window only an open live target holds the row, and live sessions run
  for hours. The row then polls every ``PAST_HIDE_POLL_SECONDS`` (120 s), the same
  cadence ``open_live_target`` already uses (``LIVE_DEFER_SECONDS``).

``SYNC_BRIDGE_PAST_HIDE_POLL_BACKOFF_ENABLED`` is a kill switch, on by default. A false
word (``false``/``off``/``0``/``no``) restores the 30 s poll past the hide window
(SCA-7791, SCA-6640).
"""

from config.refactor_modes import default_on as kill_switch_on

ENV = 'SYNC_BRIDGE_PAST_HIDE_POLL_BACKOFF_ENABLED'

HIDDEN_POLL_SECONDS = 30
PAST_HIDE_POLL_SECONDS = 120


def past_hide_poll_seconds() -> int:
    """Seconds until the next poll once the bridge's hide window has passed. Read per call."""
    return PAST_HIDE_POLL_SECONDS if kill_switch_on(ENV) else HIDDEN_POLL_SECONDS
