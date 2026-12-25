"""Only new mobile sessions with a server-issued closing reason are eligible."""

import os


def enabled() -> bool:
    return os.getenv('MOBILE_LATE_UPLOAD_ENABLED') == 'true'


def guard_active() -> bool:
    """Drain existing WAL bindings for the ledger retention window before removing the flag."""
    return os.getenv('MOBILE_LATE_UPLOAD_ENABLED') in ('true', 'drain')
