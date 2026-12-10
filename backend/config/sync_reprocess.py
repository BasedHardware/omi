"""Train 1 reprocessing controls, with explicit child kill-switch precedence.

State resolved 2026-11-01 (measured on every serving host); these are not a
margin lever — the dedupe savings (~$6-9/day weekday) were already live:

- CONVERSATION_LLM_INPUT_DEDUPE_ENABLED: reuse successful notes/L1 output when the
  effective input fingerprint is unchanged. Default on everywhere; an explicit
  'false' env is the kill switch.
- SYNC_REPROCESS_COALESCE_ENABLED: route merged-conversation reprocess through the
  enrichment-outbox quiet window instead of eager inline work. Default follows the
  outbox runtime (prod/emulator coalesce; dev hosts keep their local eager path
  because the shared outbox refuses to run there); explicit 'false' is the kill
  switch. On prod this matches the default-on SYNC_PROCESSING_HOLD path that
  already coalesces on every service.
"""

import os

from config.refactor_modes import default_off, default_on, serving_for


def _outbox_runtime() -> bool:
    # Mirror utils.enrichment.outbox.owns_runtime / processing_hold.owns_runtime:
    # the shared enrichment outbox runs only on prod or an emulator host.
    return os.getenv('OMI_ENV_STAGE', '').strip().lower() == 'prod' or bool(os.getenv('FIRESTORE_EMULATOR_HOST'))


def _enabled(name: str, *, default: bool) -> bool:
    raw = os.getenv(name)
    if serving_for('CAPTURE_COVERAGE_MODE', None):
        # Preserve the former revision-off serve-mode default: only explicit children opt in.
        return False if raw is None else default_off(name)
    if raw is None or not raw.strip():
        # A blank value is an unset value, never a blank kill switch: a dev host
        # must not fall onto the outbox path through an empty token.
        return default
    # Kill-switch grammar outside serve mode: an explicit false word turns the
    # switch off; anything else keeps the serving default (warn-once on typos).
    # refactor: superseded by explicit child precedence when CAPTURE_COVERAGE_MODE=serve
    return default_on(name)


def coalesce_enabled() -> bool:
    return _enabled('SYNC_REPROCESS_COALESCE_ENABLED', default=_outbox_runtime())


def early_abort_enabled() -> bool:
    """Kill switch: stop an enrichment run before its LLM work once its conversation's sync revision moved.

    On unless set to a false word. The checks only read ``sync_content_revision``; off restores running
    every doomed reprocess to the persist fence.
    """
    from config.refactor_modes import default_on as kill_switch_on

    return kill_switch_on('ENRICHMENT_EARLY_ABORT_ENABLED')


def fence_redirect_transfer_enabled() -> bool:
    """Kill switch: a persist-fenced enrichment run whose row a merge redirected transfers custody, not discards."""
    from config.refactor_modes import default_on as kill_switch_on

    return kill_switch_on('ENRICHMENT_FENCE_REDIRECT_TRANSFER_ENABLED')


def dedupe_enabled() -> bool:
    return _enabled('CONVERSATION_LLM_INPUT_DEDUPE_ENABLED', default=True)


# Mirrors ``utils.enrichment.outbox.LIVE_DEFER_SECONDS``, the legacy sync handler's
# empty-output defer. Kept here so the push consumer reads the same default without a
# config -> utils import.
DEFAULT_EMPTY_OUTPUT_BACKOFF_SECONDS = 120


def empty_output_backoff_seconds() -> int:
    """Kill switch: how long an empty first summary waits before its next attempt.

    Default 120s, matching the legacy ``sync_handler`` defer. ``0`` restores the
    immediate 409 that let Cloud Tasks rerun the callback at once (SCA-3667).
    """
    raw = os.getenv('ENRICHMENT_EMPTY_OUTPUT_BACKOFF_SECONDS', '').strip()
    if not raw:
        return DEFAULT_EMPTY_OUTPUT_BACKOFF_SECONDS
    try:
        return max(0, min(3600, int(raw)))
    except ValueError:
        return DEFAULT_EMPTY_OUTPUT_BACKOFF_SECONDS


def settle_seconds() -> int:
    return max(1, min(86400, int(os.getenv('SYNC_REPROCESS_SETTLE_SECONDS', '600'))))


STUCK_DEFER_PROGRESSIVE_BACKOFF_ENV = 'ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF'
# Only the live-custody causes back off progressively (SCA-7791); redirect_unresolved and
# conversation_missing keep the six-hour grace and then hourly polls.
STUCK_DEFER_PROGRESSIVE_REASONS = frozenset({'open_live_target', 'pending_live_bridge'})
# Each poll waits a quarter of the time the episode has already waited: the resume delay
# this adds is at most 25% of the wait so far, and never more than the hourly ceiling.
STUCK_DEFER_BACKOFF_FRACTION = 0.25


def stuck_defer_wait_seconds(reason: object, episode_age: float, grace_seconds: float, poll_seconds: float) -> float:
    """The least wait before the next poll of a stuck custody deferral that is ``episode_age`` old.

    Default (and every reason outside ``STUCK_DEFER_PROGRESSIVE_REASONS``): no extra wait inside
    ``grace_seconds``, then ``poll_seconds``. With ``ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF``
    on (default off, read on every call), a live-custody episode waits ``episode_age * 0.25``,
    capped at ``poll_seconds`` at every age. The caller's own requested wake stays a floor, so a
    fresh episode keeps its 30-120 s cadence for its first minutes. The poll is the only resume
    path for these causes; the backoff bounds the added delay instead of removing it.
    """
    if reason in STUCK_DEFER_PROGRESSIVE_REASONS and default_off(STUCK_DEFER_PROGRESSIVE_BACKOFF_ENV):
        return min(max(episode_age, 0.0) * STUCK_DEFER_BACKOFF_FRACTION, poll_seconds)
    return poll_seconds if episode_age >= grace_seconds else 0.0
