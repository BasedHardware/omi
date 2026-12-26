"""Kill switch for privacy-token-neutral metadata writes (SCA-3508 step a).

When on (the default), existing-document metadata writes use field-masked
updates, and the commit fence treats an ``update_time`` precondition as proof of
existence, so those writes no longer rotate the batch privacy token. Writes that
touch a privacy field, deletes, creates and upserts still rotate.

Set ``BPP_FENCE_PRECONDITION_EXEMPT=false`` in ``backend/deploy/runtime_env``
and the listen/pusher chart values to restore the previous behaviour. A live
edit alone is reverted by the next deploy unless it is folded back. Read per
call, so a new revision takes effect without code changes.
"""

from config.refactor_modes import default_on

KILL_SWITCH_ENV = 'BPP_FENCE_PRECONDITION_EXEMPT'


def masked_writes_enabled() -> bool:
    # Shared kill-switch parser: an unknown value stays on and is logged once.
    return default_on(KILL_SWITCH_ENV)
