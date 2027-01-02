"""Default-on source equivalence kill switch; accepted aliases keep their fences."""

import os


def enabled() -> bool:
    return os.getenv('BATCH_SOURCE_REUSE_ENABLED', 'true').strip().lower() in {'true', '1', 'on', 'yes'}


def racer_unsettled_ledger_enabled() -> bool:
    """Default on; false makes a racer wait for the canonical's follow-up and settled upload ledger again."""
    from config.policy.kill_switches import kill_switch

    return kill_switch('BATCH_SOURCE_RACER_UNSETTLED_LEDGER_ENABLED', log=False)
