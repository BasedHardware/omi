"""The store rule of the ``yearly-decline-step-down`` test and the mark its moves leave on a subscription.

Read from the cached flag snapshot only: no Stripe, no Redis, no Firestore beyond the snapshot's own
refresh. Kept apart from utils/auto_monthly.py so the notifications job (no Stripe secret) and the
other pricing tests can ask without importing billing code.
"""

from typing import Any, Mapping

from utils import omi_flags

TEST_FLAG_KEY = 'yearly-decline-step-down'
# Subscription metadata: the move to monthly was made by the server, not by a tap.
MOVED_KEY = 'omi_monthly_switch_auto'


def active() -> bool:
    """The store holds an active rule: the test may enroll, notify and move."""
    rule = omi_flags.snapshot().rules.get(TEST_FLAG_KEY)
    return rule is not None and rule.active


def known() -> bool:
    """The flag store was read: ``active`` and ``exists`` answer from it, not from an empty fallback."""
    return omi_flags.snapshot().loaded


def exists() -> bool:
    """The store holds the rule, active or not: the test ran or runs, and what it already did still counts."""
    return omi_flags.snapshot().rules.get(TEST_FLAG_KEY) is not None


def moved(sub: Any) -> bool:
    """This subscription was moved to monthly by the server and the test's rule still exists.

    The other pricing tests (yearly switch, cancel offer) leave such a subscription out, so one account
    is never measured in two. Deleting the rule releases them.
    """
    metadata = sub.get('metadata') if isinstance(sub, Mapping) else getattr(sub, 'metadata', None)
    marked = metadata.get(MOVED_KEY) if isinstance(metadata, Mapping) else getattr(metadata, MOVED_KEY, None)
    return marked == '1' and exists()
