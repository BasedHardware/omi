"""Whether the lock an upload arrived with still holds when its words are saved.

The lock is decided when the phone uploads. Held audio can wait for weeks, and its owner may pay
meanwhile: buying opens the conversations saved by then, not the words that land later. So the plan
is read again here, by the rule that opens a conversation when it is read (``paid_lock_recovery``).
It books no minutes and releases no audio.
"""

import logging

from utils.conversations.paid_lock_recovery import RecoveryUnavailable, eligible
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)


def opens(binding) -> bool:
    """Never holds words back: every later recording of the owner waits behind them in the chain.

    An unreadable plan saves them locked. The next locked piece of the recording and every read of
    the conversation ask again.
    """
    if not binding.is_locked or binding.record_origin:
        return False
    try:
        return eligible(binding.owner_id)
    except RecoveryUnavailable:
        record_fallback(
            component='other',
            from_mode='paid_upload_lock',
            to_mode='keep_lock',
            reason='dependency_unavailable',
            outcome='degraded',
            log=logger,
        )
        return False
